# Pergamon Agent Instructions (`AGENTS.md`)

This repository follows the open **Agent Standards** specification. All AI coding assistants (Google Antigravity, Anthropic Claude Code, OpenAI Codex, Aider, Hermes) working in this repository must strictly adhere to the guidelines below.

See the end-to-end 6-stage production workflow in [`.agents/skills/pergamon-producer/SKILL.md`](.agents/skills/pergamon-producer/SKILL.md).

---

## 1. Environment & Package Management
- **Always use `uv`**: Run commands, scripts, and tests exclusively via `uv run` (e.g. `uv run pytest`, `uv run pergamon ...`).
- If inspecting the environment directly, use `.venv/bin/python` from the project virtualenv. Never rely on the system Python.
- Dependencies are locked in `uv.lock` and defined in `pyproject.toml`.

---

## 2. Core Architectural Principles
- **Strict Separation of Core Pipeline vs. Language Packs**:
  - Never hardcode language-specific regexes, dialogue punctuation rules, or morphological/stress logic inside `pergamon/pipeline/`.
  - All language-specific behavior must live inside `pergamon/languages/<lang>/` (e.g. `pergamon/languages/en/`, `pergamon/languages/uk/`, `pergamon/languages/fr/`, `pergamon/languages/pl/`, `pergamon/languages/de/`, `pergamon/languages/ru/`) and be loaded dynamically via `pergamon.languages.load_language_pack(lang)`.
- **Pluggable Backends (`pergamon/backends/`)**:
  - All LLM backends (Ask-Gemini subscription offloading, OpenRouter, local Ollama) inherit from `LLMBackendRegistry`.
  - All TTS synthesis engines (Direct Google Gemini API `gemini_direct`, OpenRouter Audio `openrouter_audio`, ElevenLabs, Google Colab workers, local MLX/Piper) inherit from `TTSBackendRegistry`.
  - Prefer `gemini_direct` (`GEMINI_API_KEY`, `gemini-3.8-flash-tts`) with automatic OpenRouter fallback when quotas/billing fail.
- **Production Invariants & Cache Isolation**:
  - **Mode A — Fixed Script Length (Tombstoning, default for removals/dups)**: Never delete entries from `annotated_script.json` directly for routine cleanups. Use in-place zeroing (`"text": ""`, `"instruct": ""`) to preserve canonical global indices and avoid downstream cache shifts.
  - **Mode B — Two-Phase Safe Offset Expansion (`pergamon repair apply-batch`)**: When you genuinely must insert missing multi-speaker turns or split embedded author-action beats (`[CHAR] -> [NARRATOR] -> [CHAR]`), use atomic batch expansion: validate every op up front, rebuild `chapter_index.json` monotonically, stage/rename untouched cached WAVs through a temp directory (never hardlink/symlink!), and delete only superseded/modified blocks.
  - **Inode Cache Isolation**: Never use filesystem hardlinks or symlinks in `audio_cache/`. Every block WAV file must be an independent file (`st_nlink == 1`), with periodic orphan & MD5 duplicate audits (`pergamon cache-audit --check-md5`).
  - **Chapter Headings**: Every chapter $> 0$ (unless `skip_heading` is true) must generate and verify an isolated `heading_chXX.wav` before assembly; narrator recasts MUST invalidate `heading_chXX.wav` alongside `block_*_NARRATOR.wav`.
  - **Studio Audio Pacing**: Always assemble masters with studio pause standards (pre/post-heading silence, dialogue speaker change, narration transitions, chapter trailing silence).
  - **Master Packaging & Full-Album Sync**: Tag master MP3s with complete UTF-8 ID3v2 metadata (`artist`, `album_artist`, `album`, `title`, `track: N/total`, `genre`) and sync the **entire** album (never partial chapter subsets) via `pergamon finalize`.

---

## 3. Agent-Driven UX & Interaction Protocol
- **No Manual TUI / No Asking User to Run Commands**:
  - Never ask the user to manually execute complex CLI commands or navigate terminal menus.
  - The agent must execute `pergamon ... --json` directly, parse the structured output, and present choices to the human executive producer.
- **Interactive Checkboxes & Clickable Auditions**:
  - For character callsign/persona merges: present options as multi-select checkboxes.
  - For voice casting & auditions: synthesize candidate samples into `auditions/` and output clickable `file:///...` links so the user can listen directly by clicking in chat.
- **Isolated Git-Backed Book Workspaces**:
  - Each book project lives in its own standalone `BookWorkspace` directory (e.g. `/path/to/workdir/`), containing its own `project.json`, `lexicon.json`, `cast.json`, `chapter_index.json`, `annotated_script.json`, `audio_cache/`, and `final_book/`.
  - Stages automatically record local Git commits via `ws.checkpoint(stage, message)`.

---

## 4. Git Version Control Protocol
- **Periodic Local Commits**: Commit milestone features, tested modules, and documentation updates locally.
- **STRICT BAN ON `git push`**: Never execute `git push` or push changes to GitHub or any remote repository unless explicitly and unambiguously instructed by the user in a prompt.
