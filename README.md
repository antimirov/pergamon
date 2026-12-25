# Pergamon (`pergamon`)

> *When Alexandria halted the export of papyrus, the Library of Pergamon invented a new medium—parchment (`pergamenum`) and the codex.*

**Pergamon** is an agent-native, multi-voice **ebook-to-audiobook pipeline** with dynamically loaded **language packs**, Git-backed resumable book workspaces, inode-isolated audio caching, and pluggable **TTS / LLM backends**.

Instead of hardcoding one language's grammar or mixing book state with engine code, Pergamon cleanly separates the **core 6-stage pipeline** (`pergamon/pipeline/`), **language packs** (`pergamon/languages/<lang>/`), and **compute backends** (`pergamon/backends/`).

---

## Bundled Language Packs (`pergamon/languages/`)

Language packs are loaded dynamically at runtime via `load_language_pack("<code>")` (`ISO-639-1`, `ISO-639-3`, or English name).

| Code | Language | Dialogue Style | Spoken Chapter Heading Example | Slugify Example |
| :--- | :--- | :--- | :--- | :--- |
| **`en`** | English | `"..."`, `“...”` | `Chapter 10. The Long Way Home.` | `the_long_way_home` |
| **`uk`** | Українська (Ukrainian) | `— ...`, `– ...` | `Розділ десятий. Довга дорога додому.` | `dovha_doroha_dodomu` |
| **`fr`** | Français (French) | `« ... »`, `— ...` | `Chapitre 10. Le long chemin du retour.` | `le_long_chemin_du_retour` |
| **`pl`** | Polski (Polish) | `— ...`, `– ...` | `Rozdział dziesiąty. Długa droga do domu.` | `dluga_droga_do_domu` |
| **`de`** | Deutsch (German) | `„...“`, `»...«`, `"..."` | `Kapitel 10. Der lange Weg nach Hause.` | `der_lange_weg_nach_hause` |
| **`ru`** | Русский (Russian) | `— ...`, `– ...` | `Глава десятая. Долгая дорога домой.` | `dolgaya_doroga_domoy` |

Each pack encapsulates:
- **Spoken headings & unnumbered matter** (Prologue, Epilogue, Glossary, Appendix).
- **Dialogue detection & embedded author-action splitting** (`[CHAR] -> [NARRATOR] -> [CHAR]`).
- **Prosody & typography normalization** (abbreviations, currency/unit symbols, French non-breaking spaces before `; : ! ?`, Russian contextual `ё` restoration & homograph stress, per-book lexicon injection).
- **QA hooks** (`has_broken_narration_punctuation`, `extract_quoted_dialogue_candidates`, `find_mixed_script_tokens`, `strip_honorifics_for_entity_match`, `has_third_person_self_mention`).

To add a new language, drop a module at `pergamon/languages/<iso>/__init__.py` exposing `get_language_pack() -> LanguagePack` and register its aliases in `pergamon/languages/__init__.py`.

---

## Six-Stage Pipeline

1. **`ingest`**: Parse `.epub`, `.fb2`, `.txt`, `.md`, or `.html` into `source/chapters/`, detect language, estimate duration & cost, extract cover art, and initialize a Git-backed workspace.
2. **`lexicon`**: Scan proper nouns, acronyms, and hyphenated terms; verify stressed/phonetic overrides; surgically refresh only matching WAV blocks (`pergamon lexicon refresh`).
3. **`script` & `verify`**: Segment narration/dialogue, resolve speakers, enforce deterministic hard gates (prompt leaks, JSON leaks, mojibake, mixed-script tokens, orphan punctuation, unknown speakers, duplicates, monotonicity), and report deep advisories (EPUB sentence coverage, low-overlap chunks, broken dashes, trapped quotes, cast parity).
4. **`cast`**: Entity-persona resolution (`CastRegistry`) unifying aliases, radio/intercom/telepathy callsigns (same voice actor + DSP filter chain), and chapter-scoped role tags; browse voices via Gemini Extended Voice Library (`pergamon voices list`); render auditions and multi-voice scene previews.
5. **`synthesize`**: Group consecutive chunks per speaker (`max_chars=650`), render dual simultaneous speakers, enforce strict inode isolation (`st_nlink == 1`), audit MD5 duplicates / orphans / tiny files / CPS bounds, assemble MP3s with studio pauses and timeline JSONs (`chXX_timeline.json`).
6. **`finalize`**: Validate UTF-8 ID3v2 tags (`mutagen` with `ffprobe` fallback), package `final_book/` with `cover.png`, and perform SMB-safe full-album sync with NFC/NFD normalization and byte-size parity verification.

---

## Backends (`pergamon/backends/`)

**Implemented**
- **`gemini_direct`** (`pergamon.backends.gemini_direct`): Direct Google Gemini Interactions API (`POST /v1beta/interactions`, `gemini-3.8-flash-tts`) with structured `speech_metadata.style` annotations, WAV & raw 24 kHz PCM decoding, Extended Voice Library (`GET /v1beta/voices`), prompted Voice Design (`POST /v1beta/voices`), and automatic OpenRouter fallback on `402`/`403` or billing/credit `429`.
- **`openrouter_audio`** (`pergamon.backends.openrouter`): OpenRouter Audio Speech API (`google/gemini-3.8-flash-tts`) with automatic subsentence splitting on empty-stream `502` responses and full DSP post-processing (pitch, speed, warmth, presence, radio/helmet/intercom/telepathy/whisper/megaphone, short-utterance RMS normalization).

**Planned / Roadmap**
- ElevenLabs API backend adapter
- Google Colab GPU worker notebooks
- Local offline TTS backends (Kokoro / Piper / Qwen3-TTS / MLX)
- Built-in local LLM annotation runner (Ollama / LiteRT)

---

## Quickstart

Requires **Python 3.11+**, **[uv](https://docs.astral.sh/uv/)**, and **`ffmpeg`**.

```bash
# Install dependencies & run tests
uv sync
uv run pytest -v

# Install global `pergamon` CLI (editable)
uv tool install --force --editable .
```

Configure at least one API key in your environment, `<workspace>/.env`, or `~/.config/pergamon/.env`:

```bash
export GEMINI_API_KEY="your-gemini-api-key"         # preferred (`--backend auto`)
export OPENROUTER_API_KEY="your-openrouter-api-key" # automatic fallback or `--backend openrouter_audio`
```

### Core CLI Commands

```bash
# Inspect feasibility & projected cost before creating a workspace
pergamon inspect path/to/book.epub --json

# Ingest into a Git-backed session (optionally inherit cast/lexicon from a prequel)
pergamon ingest path/to/book.epub --id mybook-en --json

# Check pipeline state & recommended next command
pergamon status -s mybook-en --json

# Manage pronunciation lexicon & invalidate only affected cached WAVs
pergamon lexicon scan -s mybook-en --save
pergamon lexicon set -s mybook-en --term "Kaelen" --stressed "KAY-len"
pergamon lexicon refresh -s mybook-en --terms "Kaelen" --chapters 0..10

# Run hard quality gates + EPUB coverage & cast parity advisories
pergamon verify -s mybook-en --check-cast --epub path/to/book.epub --json

# Browse Gemini Extended Voice Library, audition, assign, preview
pergamon voices list --lang en-US --gender male --json
pergamon cast audition -s mybook-en --entity narrator --voices Algieba,Orus --render --json
pergamon cast assign -s mybook-en --entity narrator --voice Algieba --warmth 2.5
pergamon preview -s mybook-en --chapter 1 --blocks 6 --json

# Synthesize chapters & audit cache integrity
pergamon synthesize -s mybook-en --chapters 0..2 --backend auto --concurrency 4
pergamon cache-audit -s mybook-en --check-md5 --strict-cps --json

# Locate timestamp & apply Mode A (in-place) or Mode B (batch shifting) repairs
pergamon locate -s mybook-en --chapter 1 --at 14:22 --json
pergamon repair speaker -s mybook-en --chunk 142 --speaker ALICE
pergamon repair apply-batch -s mybook-en --plan fixes.json --dry-run --json
pergamon script realign-index -s mybook-en --epub path/to/book.epub --json

# Validate UTF-8 ID3 tags, package final_book/, and optionally sync full album to external drive
pergamon finalize -s mybook-en --secondary-dir /path/to/archive --dry-run --json
```

---

## Agent Skill & Playbooks

Pergamon ships a ready-to-use agent workflow skill in [`.agents/skills/pergamon-producer/`](.agents/skills/pergamon-producer/SKILL.md) with progressive-disclosure reference playbooks covering:
- `references/script-audit-playbook.md` — multi-pass script verification & surgical repair rules
- `references/casting-and-prosody.md` — casting, DSP modalities, `speech_metadata.style`, and lexicon habits
- `references/cache-and-repair.md` — inode isolation, Mode A vs. Mode B repair, and chapter index realignment
- `references/backends-and-economics.md` — `gemini_direct` vs. `openrouter_audio` fallback and cost guidelines

---

## Repository Layout

```text
pergamon/
├── pyproject.toml
├── LICENSE
├── README.md
├── AGENTS.md
├── .github/workflows/ci.yml
├── .agents/skills/pergamon-producer/  # Directed 6-stage agent workflow & playbooks
├── tests/                             # Unit & integration test suite
└── pergamon/
    ├── __init__.py
    ├── cli.py                         # Agent-first CLI (`pergamon ...`)
    ├── workspace.py                   # Git-backed BookWorkspace & SessionRegistry
    ├── pipeline/                      # ingest, lexicon, script, verify, casting, synthesize, ops, finalize, migrate
    ├── languages/                     # Dynamic packs: base, en, uk, fr, pl, de, ru
    └── backends/                      # registry, gemini_direct, openrouter
```

## License

[MIT](LICENSE)
