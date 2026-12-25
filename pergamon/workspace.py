"""Self-Contained, Version-Controlled Book Project Workspace (`BookWorkspace`) & Multi-Session Registry.

Supports:
1. Parallel sessions across different books or different languages/editions of the same book
   (e.g., `mybook-en` and `mybook-fr` running simultaneously without collision).
2. Central `SessionRegistry` (`~/.config/pergamon/registry.json` or custom registry path)
   that tracks all sessions regardless of where their workdirs or external audio drives live.
3. Optional split storage (`audio_dir`): keep fast Git-tracked JSON scripts on local SSD while
   storing heavy multi-GB `audio_cache/` and `final_book/` on an external volume.
4. Per-session live lockfile (`.lock.json`) with PID liveness checking (`IDLE` vs `RUNNING`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional
import warnings


RUNTIME_IGNORE_PATTERNS = [
    "# Runtime lockfile & temporary scratch files",
    ".lock.json",
    ".env",
    "*.env",
    "tmp/",
    "*.tmp",
    ".DS_Store",
]

GITIGNORE_PRESETS: Dict[str, Dict[str, Any]] = {
    "default": {
        "description": "Lean Git: ignores raw audio cache and final masters (tracked via cache_manifest.json instead)",
        "ignore_audio_cache": True,
        "ignore_audio_output": True,
        "ignore_final_book": True,
        "ignore_auditions": True,
    },
    "track-masters": {
        "description": "Safe Masters: tracks final_book MP3 masters and auditions in Git, ignores raw WAV cache",
        "ignore_audio_cache": True,
        "ignore_audio_output": True,
        "ignore_final_book": False,
        "ignore_auditions": False,
    },
    "track-all": {
        "description": "Full Archive: tracks all audio_cache WAV blocks, auditions, and final_book MP3s in local Git",
        "ignore_audio_cache": False,
        "ignore_audio_output": False,
        "ignore_final_book": False,
        "ignore_auditions": False,
    },
}


def render_gitignore(
    ignore_audio_cache: bool = True,
    ignore_audio_output: bool = True,
    ignore_final_book: bool = True,
    ignore_auditions: bool = True,
) -> str:
    lines = [
        "# Pergamon Audiobook Workspace .gitignore",
        "# Binary audio caches & rendered masters",
    ]
    if ignore_audio_cache:
        lines.append("audio_cache/")
    else:
        lines.append("# audio_cache/ (TRACKED in Git per user config)")

    if ignore_audio_output:
        lines.append("audio_output/")
    else:
        lines.append("# audio_output/ (TRACKED in Git per user config)")

    if ignore_final_book:
        lines.append("final_book/")
    else:
        lines.append("# final_book/ (TRACKED in Git per user config)")

    if ignore_auditions:
        lines.append("auditions/*.wav")
    else:
        lines.append("# auditions/*.wav (TRACKED in Git per user config)")

    lines.append("")
    lines.extend(RUNTIME_IGNORE_PATTERNS)
    lines.append("")
    return "\n".join(lines)


WORKSPACE_GITIGNORE = render_gitignore()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_pid_Running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


@dataclass
class WorkspaceMetadata:
    """Metadata stored in `<workdir>/project.json`."""

    session_id: str
    book_id: str
    title: str
    author: str
    language: str
    source_ebook: str
    created_at: str
    audio_dir: Optional[str] = None
    current_stage: str = "init"
    total_chapters: int = 0
    inherited_from_session: Optional[str] = None


@dataclass
class SessionStatus:
    """Live status snapshot of a registered session for agent/CLI inspection."""

    session_id: str
    book_id: str
    title: str
    author: str
    language: str
    workdir: str
    audio_dir: str
    current_stage: str
    is_running: bool
    active_pid: Optional[int] = None
    active_task: Optional[str] = None
    ask_gemini_session_prefix: str = ""
    inherited_from: Optional[str] = None


class BookWorkspace:
    """Manages an isolated, Git-backed audiobook production directory for a single book session."""

    def __init__(self, workdir: Path, audio_dir: Optional[Path] = None) -> None:
        self.workdir = Path(workdir).resolve()
        self.project_file = self.workdir / "project.json"
        self.lexicon_file = self.workdir / "lexicon.json"
        self.cast_file = self.workdir / "cast.json"
        self.chapters_file = self.workdir / "chapter_index.json"
        self.script_file = self.workdir / "annotated_script.json"
        self.cache_manifest_file = self.workdir / "cache_manifest.json"
        self.logbook_file = self.workdir / "PRODUCTION_LOG.md"
        self.lock_file = self.workdir / ".lock.json"

        # Check if project.json specifies an external audio_dir
        effective_audio_root = Path(audio_dir).resolve() if audio_dir else None
        if effective_audio_root is None and self.project_file.exists():
            try:
                meta = json.loads(self.project_file.read_text(encoding="utf-8"))
                if meta.get("audio_dir"):
                    effective_audio_root = Path(meta["audio_dir"]).resolve()
            except Exception:
                pass

        self.audio_root = effective_audio_root or self.workdir
        self.source_dir = self.workdir / "source"
        self.auditions_dir = self.audio_root / "auditions"
        self.audio_cache_dir = self.audio_root / "audio_cache"
        self.audio_output_dir = self.audio_root / "audio_output"
        self.final_book_dir = self.audio_root / "final_book"

    @classmethod
    def initialize(
        cls,
        workdir: Path,
        book_id: str,
        title: str,
        author: str,
        language: str = "ru",
        source_ebook: str = "",
        session_id: Optional[str] = None,
        audio_dir: Optional[Path] = None,
        gitignore_preset: str = "default",
    ) -> "BookWorkspace":
        """Create a new book workspace directory and initialize its local Git repository."""
        resolved_session_id = session_id or f"{book_id}-{language}"
        ws = cls(workdir, audio_dir=audio_dir)

        for directory in (
            ws.workdir,
            ws.source_dir,
            ws.auditions_dir,
            ws.audio_cache_dir,
            ws.audio_output_dir,
            ws.final_book_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

        gitignore_path = ws.workdir / ".gitignore"
        if not gitignore_path.exists():
            cfg = GITIGNORE_PRESETS.get(gitignore_preset, GITIGNORE_PRESETS["default"])
            content = render_gitignore(
                ignore_audio_cache=cfg["ignore_audio_cache"],
                ignore_audio_output=cfg["ignore_audio_output"],
                ignore_final_book=cfg["ignore_final_book"],
                ignore_auditions=cfg["ignore_auditions"],
            )
            gitignore_path.write_text(content, encoding="utf-8")

        if not ws.project_file.exists():
            meta = WorkspaceMetadata(
                session_id=resolved_session_id,
                book_id=book_id,
                title=title,
                author=author,
                language=language,
                source_ebook=source_ebook,
                created_at=_utc_now(),
                audio_dir=str(Path(audio_dir).resolve()) if audio_dir else None,
                current_stage="init",
            )
            ws._write_json(ws.project_file, asdict(meta))

        if not ws.lexicon_file.exists():
            ws._write_json(ws.lexicon_file, {"language": language, "terms": {}})

        if not ws.cast_file.exists():
            ws._write_json(ws.cast_file, {"entities": {}, "aliases": []})

        if not ws.cache_manifest_file.exists():
            ws._write_json(ws.cache_manifest_file, {"blocks": {}})

        if not ws.logbook_file.exists():
            ws.logbook_file.write_text(
                f"# Production Logbook: {author} — {title}\n\n"
                f"- **Session ID**: `{resolved_session_id}`\n"
                f"- **Book ID**: `{book_id}`\n"
                f"- **Language Pack**: `{language}`\n\n"
                "## Chronological Checkpoints\n",
                encoding="utf-8",
            )

        ws._init_git_repo()
        ws.checkpoint("init", f"Initialize book workspace '{resolved_session_id}' for '{title}' ({language})")
        return ws

    def load_metadata(self) -> WorkspaceMetadata:
        data = json.loads(self.project_file.read_text(encoding="utf-8"))
        # Backwards compatibility if session_id was omitted
        if "session_id" not in data:
            data["session_id"] = f"{data['book_id']}-{data.get('language', 'ru')}"
        if "audio_dir" not in data:
            data["audio_dir"] = None
        if "current_stage" not in data:
            data["current_stage"] = "init"
        if "total_chapters" not in data:
            data["total_chapters"] = 0
        if "inherited_from_session" not in data:
            data["inherited_from_session"] = None
        valid_keys = {f.name for f in fields(WorkspaceMetadata)}
        filtered_data = {k: v for k, v in data.items() if k in valid_keys}
        return WorkspaceMetadata(**filtered_data)

    def save_metadata(self, meta: WorkspaceMetadata) -> None:
        """Persist updated workspace metadata to project.json."""
        self.project_file.write_text(
            json.dumps(asdict(meta), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def acquire_lock(self, stage: str, task_detail: str = "") -> None:
        """Acquire a per-session lockfile recording the current PID and active operation."""
        if self.lock_file.exists():
            try:
                lock = json.loads(self.lock_file.read_text(encoding="utf-8"))
                existing_pid = int(lock.get("pid", 0))
                if existing_pid != os.getpid() and _is_pid_Running(existing_pid):
                    raise RuntimeError(
                        f"Session '{self.workdir.name}' is currently locked by active PID {existing_pid} "
                        f"({lock.get('stage')}: {lock.get('task_detail')})"
                    )
            except (ValueError, json.JSONDecodeError):
                pass

        self._write_json(
            self.lock_file,
            {
                "pid": os.getpid(),
                "stage": stage,
                "task_detail": task_detail,
                "started_at": _utc_now(),
            },
        )

    def release_lock(self) -> None:
        """Release the per-session lockfile."""
        if self.lock_file.exists():
            self.lock_file.unlink()

    def get_status(self) -> SessionStatus:
        """Inspect live session metadata and lock state without mutating anything."""
        meta = self.load_metadata()
        is_running = False
        active_pid: Optional[int] = None
        active_task: Optional[str] = None

        if self.lock_file.exists():
            try:
                lock = json.loads(self.lock_file.read_text(encoding="utf-8"))
                pid = int(lock.get("pid", 0))
                if _is_pid_Running(pid):
                    is_running = True
                    active_pid = pid
                    active_task = f"{lock.get('stage', '')}: {lock.get('task_detail', '')}".strip(": ")
            except Exception:
                pass

        return SessionStatus(
            session_id=meta.session_id,
            book_id=meta.book_id,
            title=meta.title,
            author=meta.author,
            language=meta.language,
            workdir=str(self.workdir),
            audio_dir=str(self.audio_root),
            current_stage=meta.current_stage,
            is_running=is_running,
            active_pid=active_pid,
            active_task=active_task,
            ask_gemini_session_prefix=f"pergamon-{meta.session_id}",
            inherited_from=meta.inherited_from_session,
        )

    def inherit_from(self, source_ws: "BookWorkspace") -> Dict[str, Any]:
        """Inherit verified pronunciation lexicon terms and character cast profiles from a previous book session.

        Essential for sequel continuity (e.g. Book 2 of a series inheriting from Book 1).
        Preserves established character voices, pitch tunings, radio DSP profiles, and
        lexicon pronunciation rules while zeroing out line counts and chapters for the new book.
        """
        if not source_ws.project_file.exists():
            raise FileNotFoundError(f"Source workspace has no project.json at {source_ws.workdir}")

        source_meta = source_ws.load_metadata()
        target_meta = self.load_metadata()

        # 1. Inherit Lexicon
        count_terms = 0
        target_lex = {"language": target_meta.language, "terms": {}}
        if self.lexicon_file.exists():
            try:
                target_lex = json.loads(self.lexicon_file.read_text(encoding="utf-8"))
            except Exception:
                target_lex = {"language": target_meta.language, "terms": {}}

        if "terms" not in target_lex:
            target_lex["terms"] = {}

        if source_ws.lexicon_file.exists():
            try:
                source_lex = json.loads(source_ws.lexicon_file.read_text(encoding="utf-8"))
                for term_key, term_val in source_lex.get("terms", {}).items():
                    if term_key not in target_lex["terms"]:
                        target_lex["terms"][term_key] = term_val
                        count_terms += 1
                    elif term_val.get("user_verified") and not target_lex["terms"][term_key].get("user_verified"):
                        target_lex["terms"][term_key] = term_val
                        count_terms += 1
            except Exception as e:
                warnings.warn(f"Failed to read source lexicon: {e}", stacklevel=2)

        self._write_json(self.lexicon_file, target_lex)

        # 2. Inherit Cast & Aliases
        count_entities = 0
        count_aliases = 0
        from pergamon.pipeline.casting import CastRegistry, CharacterEntity, PersonaAlias, RoleTier, VoiceProfile

        target_cast = CastRegistry()
        if self.cast_file.exists():
            try:
                target_cast = CastRegistry.from_dict(json.loads(self.cast_file.read_text(encoding="utf-8")))
            except Exception:
                target_cast = CastRegistry()

        if source_ws.cast_file.exists():
            try:
                source_cast = CastRegistry.from_dict(json.loads(source_ws.cast_file.read_text(encoding="utf-8")))

                # Copy entities that have established voices
                for eid, src_ent in source_cast.entities.items():
                    if not src_ent.voice.voice_id:
                        continue
                    if eid in target_cast.entities:
                        tgt_ent = target_cast.entities[eid]
                        if not tgt_ent.voice.voice_id:
                            tgt_ent.voice = src_ent.voice
                            count_entities += 1
                        if not tgt_ent.description and src_ent.description:
                            tgt_ent.description = src_ent.description
                        if tgt_ent.gender in ("unknown", "") and src_ent.gender:
                            tgt_ent.gender = src_ent.gender
                    else:
                        new_ent = CharacterEntity(
                            entity_id=src_ent.entity_id,
                            canonical_name=src_ent.canonical_name,
                            gender=src_ent.gender,
                            role_tier=RoleTier.MINOR,
                            description=src_ent.description,
                            voice=VoiceProfile(
                                backend=src_ent.voice.backend,
                                voice_id=src_ent.voice.voice_id,
                                pitch_semitones=src_ent.voice.pitch_semitones,
                                speed=src_ent.voice.speed,
                                warmth_db=src_ent.voice.warmth_db,
                                default_instruct=src_ent.voice.default_instruct,
                            ),
                            line_count=0,
                            chapters_present=[],
                            sample_quotes=[],
                        )
                        target_cast.add_entity(new_ent, create_default_alias=False)
                        count_entities += 1

                # Copy aliases for inherited entities
                for src_alias in source_cast.aliases:
                    if src_alias.entity_id in target_cast.entities:
                        norm_tag = src_alias.surface_tag.strip().upper()
                        already_present = any(
                            a.surface_tag == norm_tag and a.modality == src_alias.modality
                            for a in target_cast.aliases
                        )
                        if not already_present:
                            target_cast.add_alias(
                                PersonaAlias(
                                    surface_tag=norm_tag,
                                    entity_id=src_alias.entity_id,
                                    modality=src_alias.modality,
                                    chapter_start=None,
                                    chapter_end=None,
                                    instruct_override=src_alias.instruct_override,
                                    notes=f"Inherited from {source_meta.session_id}: {src_alias.notes}".strip(": "),
                                )
                            )
                            count_aliases += 1

                target_cast.save(self.cast_file)
            except Exception as e:
                warnings.warn(f"Failed to inherit cast: {e}", stacklevel=2)

        # 3. Update project metadata
        target_meta.inherited_from_session = source_meta.session_id
        self.save_metadata(target_meta)

        # 4. Checkpoint commit
        commit_sha = self.checkpoint(
            "inherit",
            f"Inherit series continuity from '{source_meta.session_id}': "
            f"{count_terms} lexicon terms, {count_entities} cast profiles, {count_aliases} aliases",
        )

        return {
            "source_session": source_meta.session_id,
            "target_session": target_meta.session_id,
            "terms_inherited": count_terms,
            "entities_inherited": count_entities,
            "aliases_inherited": count_aliases,
            "commit": commit_sha or "",
        }

    def get_gitignore_status(self) -> Dict[str, Any]:
        """Inspect current .gitignore rules and report which audio categories are tracked in Git."""
        gitignore_path = self.workdir / ".gitignore"
        if not gitignore_path.exists():
            return {
                "exists": False,
                "audio_cache_ignored": True,
                "audio_output_ignored": True,
                "final_book_ignored": True,
                "auditions_ignored": True,
                "tracked_categories": [],
                "ignored_categories": ["audio_cache", "audio_output", "final_book", "auditions"],
                "path": str(gitignore_path),
            }

        content = gitignore_path.read_text(encoding="utf-8")
        lines = [line.strip() for line in content.splitlines()]

        # Active ignore lines (not commented out)
        active_lines = {line for line in lines if line and not line.startswith("#")}

        audio_cache_ignored = any(line.startswith("audio_cache") for line in active_lines)
        audio_output_ignored = any(line.startswith("audio_output") for line in active_lines)
        final_book_ignored = any(line.startswith("final_book") for line in active_lines)
        auditions_ignored = any(line.startswith("auditions") for line in active_lines)

        tracked: List[str] = []
        ignored: List[str] = []

        for name, is_ign in [
            ("audio_cache", audio_cache_ignored),
            ("audio_output", audio_output_ignored),
            ("final_book", final_book_ignored),
            ("auditions", auditions_ignored),
        ]:
            if is_ign:
                ignored.append(name)
            else:
                tracked.append(name)

        return {
            "exists": True,
            "audio_cache_ignored": audio_cache_ignored,
            "audio_output_ignored": audio_output_ignored,
            "final_book_ignored": final_book_ignored,
            "auditions_ignored": auditions_ignored,
            "tracked_categories": tracked,
            "ignored_categories": ignored,
            "path": str(gitignore_path),
        }

    def update_gitignore(
        self,
        preset: Optional[str] = None,
        track: Optional[List[str]] = None,
        ignore: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Reconfigure .gitignore to track or ignore audio categories (e.g. final_book, auditions, audio_cache)."""
        current = self.get_gitignore_status()

        if preset:
            if preset not in GITIGNORE_PRESETS:
                raise ValueError(f"Unknown preset '{preset}'. Available: {list(GITIGNORE_PRESETS.keys())}")
            cfg = GITIGNORE_PRESETS[preset]
            flags = {
                "ignore_audio_cache": cfg["ignore_audio_cache"],
                "ignore_audio_output": cfg["ignore_audio_output"],
                "ignore_final_book": cfg["ignore_final_book"],
                "ignore_auditions": cfg["ignore_auditions"],
            }
        else:
            flags = {
                "ignore_audio_cache": current["audio_cache_ignored"],
                "ignore_audio_output": current["audio_output_ignored"],
                "ignore_final_book": current["final_book_ignored"],
                "ignore_auditions": current["auditions_ignored"],
            }

        def _norm_cat(c: str) -> str:
            clean = c.strip().lower().replace("-", "_").rstrip("/")
            if clean in ("final", "final_book", "masters", "master"):
                return "final_book"
            if clean in ("cache", "audio_cache"):
                return "audio_cache"
            if clean in ("audition", "auditions"):
                return "auditions"
            if clean in ("output", "audio_output"):
                return "audio_output"
            return clean

        if track:
            for item in track:
                key = f"ignore_{_norm_cat(item)}"
                if key in flags:
                    flags[key] = False

        if ignore:
            for item in ignore:
                key = f"ignore_{_norm_cat(item)}"
                if key in flags:
                    flags[key] = True

        new_content = render_gitignore(
            ignore_audio_cache=flags["ignore_audio_cache"],
            ignore_audio_output=flags["ignore_audio_output"],
            ignore_final_book=flags["ignore_final_book"],
            ignore_auditions=flags["ignore_auditions"],
        )
        gitignore_path = self.workdir / ".gitignore"
        gitignore_path.write_text(new_content, encoding="utf-8")

        new_status = self.get_gitignore_status()
        tracked_desc = ", ".join(new_status["tracked_categories"]) or "none"
        ignored_desc = ", ".join(new_status["ignored_categories"]) or "none"

        commit_sha = self.checkpoint(
            "gitignore",
            f"Configure .gitignore (tracked in Git: [{tracked_desc}], ignored: [{ignored_desc}])",
        )
        new_status["commit"] = commit_sha or ""
        return new_status

    def _init_git_repo(self) -> None:
        git_dir = self.workdir / ".git"
        if not git_dir.exists():
            subprocess.run(["git", "init", "-b", "main"], cwd=self.workdir, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Pergamon Studio"], cwd=self.workdir, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "studio@pergamon.local"], cwd=self.workdir, check=True, capture_output=True)

    def checkpoint(self, stage: str, message: str) -> Optional[str]:
        """Update current_stage, record an entry in PRODUCTION_LOG.md, and create a local Git commit."""
        if self.project_file.exists():
            meta = self.load_metadata()
            meta.current_stage = stage
            self._write_json(self.project_file, asdict(meta))

        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        if self.logbook_file.exists():
            with self.logbook_file.open("a", encoding="utf-8") as f:
                f.write(f"- **[{timestamp}] `{stage}`**: {message}\n")

        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=self.workdir,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        if not status:
            return None

        subprocess.run(["git", "add", "-A"], cwd=self.workdir, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", f"checkpoint({stage}): {message}"],
            cwd=self.workdir,
            check=True,
            capture_output=True,
        )
        rev = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=self.workdir,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        return rev

    def history(self, limit: int = 10) -> List[str]:
        """Return recent workspace checkpoint commits."""
        res = subprocess.run(
            ["git", "log", f"-n{limit}", "--oneline"],
            cwd=self.workdir,
            check=True,
            capture_output=True,
            text=True,
        )
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]

    @staticmethod
    def _write_json(path: Path, data: Dict[str, Any]) -> None:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class SessionRegistry:
    """Tracks multiple parallel Pergamon book sessions across local and external storage locations."""

    def __init__(
        self,
        registry_file: Optional[Path] = None,
        default_sessions_root: Optional[Path] = None,
    ) -> None:
        config_home = Path(os.environ.get("PERGAMON_CONFIG_DIR", Path.home() / ".config" / "pergamon"))
        self.registry_file = Path(registry_file) if registry_file else (config_home / "registry.json")
        self.default_sessions_root = (
            Path(default_sessions_root)
            if default_sessions_root
            else (config_home / "sessions")
        )

    def _load_raw(self) -> Dict[str, Dict[str, Any]]:
        if not self.registry_file.exists():
            return {}
        try:
            data = json.loads(self.registry_file.read_text(encoding="utf-8"))
            return data.get("sessions", {})
        except Exception:
            return {}

    def _save_raw(self, sessions: Dict[str, Dict[str, Any]]) -> None:
        self.registry_file.parent.mkdir(parents=True, exist_ok=True)
        self.registry_file.write_text(
            json.dumps({"sessions": sessions}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def create_session(
        self,
        book_id: str,
        title: str,
        author: str,
        language: str = "ru",
        source_ebook: str = "",
        session_id: Optional[str] = None,
        workdir: Optional[Path] = None,
        audio_dir: Optional[Path] = None,
        inherit_from: Optional[str] = None,
        gitignore_preset: str = "default",
    ) -> BookWorkspace:
        """Create and register a new isolated book session (in default root or custom `--dir`)."""
        sid = session_id or f"{book_id}-{language}"
        target_workdir = Path(workdir).resolve() if workdir else (self.default_sessions_root / sid).resolve()
        ws = BookWorkspace.initialize(
            workdir=target_workdir,
            book_id=book_id,
            title=title,
            author=author,
            language=language,
            source_ebook=source_ebook,
            session_id=sid,
            audio_dir=audio_dir,
            gitignore_preset=gitignore_preset,
        )
        self.register_existing(ws, session_id=sid)
        if inherit_from:
            source_ws = self.get_workspace(inherit_from)
            ws.inherit_from(source_ws)
        return ws

    def register_existing(self, ws: BookWorkspace, session_id: Optional[str] = None) -> str:
        """Register an existing BookWorkspace directory in the central registry."""
        meta = ws.load_metadata()
        sid = session_id or meta.session_id
        sessions = self._load_raw()
        sessions[sid] = {
            "session_id": sid,
            "workdir": str(ws.workdir),
            "audio_dir": str(ws.audio_root),
            "book_id": meta.book_id,
            "title": meta.title,
            "author": meta.author,
            "language": meta.language,
            "registered_at": _utc_now(),
        }
        self._save_raw(sessions)
        return sid

    def get_workspace(self, session_id_or_path: str) -> BookWorkspace:
        """Resolve either a short registered session_id (e.g. 'mybook-en') or a direct filesystem path."""
        sessions = self._load_raw()
        if session_id_or_path in sessions:
            entry = sessions[session_id_or_path]
            return BookWorkspace(Path(entry["workdir"]), audio_dir=Path(entry["audio_dir"]))

        candidate = Path(session_id_or_path).expanduser().resolve()
        if (candidate / "project.json").exists():
            return BookWorkspace(candidate)

        raise KeyError(
            f"Session '{session_id_or_path}' not found in registry ({self.registry_file}) "
            f"and is not a valid workspace path."
        )

    def list_sessions(self) -> List[SessionStatus]:
        """Return live status objects for all registered sessions."""
        sessions = self._load_raw()
        results: List[SessionStatus] = []
        for _sid, entry in sorted(sessions.items()):
            wpath = Path(entry["workdir"])
            if (wpath / "project.json").exists():
                ws = BookWorkspace(wpath, audio_dir=Path(entry.get("audio_dir", wpath)))
                results.append(ws.get_status())
        return results
