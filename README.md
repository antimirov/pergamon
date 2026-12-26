# Pergamon (`pergamon`)

> *When papyrus supplies from Egypt grew scarce, the Library of Pergamon scaled up and refined parchment production (`charta pergamena`) — giving the durable new writing medium its name.*

**Pergamon** is an agent-native, multi-voice **ebook-to-audiobook pipeline** with dynamically loaded **language packs**, Git-backed resumable book workspaces, inode-isolated audio caching, and pluggable **TTS / LLM backends**.

Instead of hardcoding one language's grammar or mixing book state with engine code, Pergamon cleanly separates the **core 6-stage pipeline** (`pergamon/pipeline/`), **language packs** (`pergamon/languages/<lang>/`), and **compute backends** (`pergamon/backends/`).

---

## Why Pergamon?

If a book already has a great recording on Audible or Storytel, buy or listen to it there — nothing beats a master human performance. But most stores focus on mainstream releases, which leaves out the vast majority of literature. For many readers, the rare, older, niche, or non-English books they actually want to hear have never been narrated — and probably never will be. Now there is a way to voice them properly.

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

```mermaid
flowchart LR
    A["1. Ingest\nEPUB / FB2 / TXT"] --> B["2. Lexicon\nProper Nouns & Stress"]
    B --> C["3. Script & Verify\nSplit, Attribute, QA Gates"]
    C --> D["4. Cast & Audition\nEntities, DSP, Voice Library"]
    D --> E["5. Synthesize\nCached WAVs + MP3 Assembly"]
    E --> F["6. Finalize\nCover Art, ID3v2 & Full-Album Sync"]
    E -. "Listen & Locate MM:SS" .-> R["Surgical Repair\nMode A / Mode B"]
    R -. "Re-render Only Changed Blocks" .-> E
```

1. **`ingest`**: Parse `.epub`, `.fb2`, `.txt`, `.md`, or `.html` into `source/chapters/`, detect language, estimate duration & cost, extract cover art, and initialize a Git-backed workspace.
2. **`lexicon`**: Scan proper nouns, acronyms, and hyphenated terms; verify stressed/phonetic overrides; surgically refresh only matching WAV blocks (`pergamon lexicon refresh`).
3. **`script` & `verify`**: Segment narration/dialogue, resolve speakers, enforce deterministic hard gates (prompt leaks, JSON leaks, mojibake, mixed-script tokens, orphan punctuation, unknown speakers, duplicates, monotonicity), and report deep advisories (EPUB sentence coverage, low-overlap chunks, broken dashes, trapped quotes, cast parity).
4. **`cast`**: Entity-persona resolution (`CastRegistry`) unifying aliases, radio/intercom/telepathy callsigns (same voice actor + DSP filter chain), and chapter-scoped role tags; browse voices via Gemini Extended Voice Library (`pergamon voices list`); render auditions and multi-voice scene previews.
5. **`synthesize`**: Group consecutive chunks per speaker (`max_chars=650`), render dual simultaneous speakers, enforce strict inode isolation (`st_nlink == 1`), audit MD5 duplicates / orphans / tiny files / CPS bounds, assemble MP3s with studio pauses and timeline JSONs (`chXX_timeline.json`).
6. **`finalize`**: Validate UTF-8 ID3v2 tags (`mutagen` with `ffprobe` fallback), package `final_book/` with square audiobook cover art (`cover.png` + optional `--embed-cover` ID3v2 `APIC` embedding), and perform SMB-safe full-album sync with NFC/NFD normalization and byte-size parity verification.

### Cover Artwork (The Chef's Kiss)

Every finished audiobook looks like a proper release in BookPlayer, Apple Books, Prologue, and Smart Audiobook Player:
- **Automatic extraction**: `pergamon ingest` extracts embedded cover art from `.epub` and `.fb2` ebooks directly into `<workspace>/cover.png`.
- **Agent-generated custom covers**: If the source book has no cover (e.g., `.txt`/`.md`) or a low-resolution ebook thumbnail, the `pergamon-producer` skill prompts the Executive Producer to generate bespoke square (`1:1`) audiobook cover art tailored to the title, author, and genre — or drop in custom artwork at `<workspace>/cover.png`.
- **Dual delivery**: `pergamon finalize` copies `cover.png` into the album folder (and any external backup volume) and supports `--embed-cover` to embed PNG/JPEG artwork directly into every chapter MP3 as an ID3v2 `APIC` front-cover frame.

---

## Book Workspace & Output Directory Structure

Producing a full-cast 20–40 hour audiobook is not a one-shot script run — it is a **multi-day, iterative production process** spanning script audits, pronunciation fixes, voice auditions, chapter-by-chapter synthesis, and post-listening surgical repairs.

Most automated, one-click ebook-to-audio tools follow the **Pareto principle (the 80/20 rule)**: they get you **80% of the way there in 20% of the time**. Pergamon is built for the opposite half of the curve: **finishing that last 20% in 80% of the time**. Diminishing returns apply here — caught misattributions, fixed stresses, clean pacing, distinct character voices, and post-listening repairs are what separate a genuine audiobook from auto-generated text-to-speech. The north star is the benchmark set by master human narrators like **Humphrey Bower** (e.g. *Shantaram* and *The Power of One*) — Pergamon aims to get as close as possible to that level of craft.

For that reason, **every book session lives in its own standalone, local Git-backed workspace** (registered in `~/.config/pergamon/registry.json`, so multiple books or language editions can run in parallel without colliding):

- **Automatic Git checkpoints**: Every stage (`ingest`, `lexicon`, `script`, `cast`, `repair`, `synthesize`, `inherit`) commits JSON state changes locally and appends a timestamped entry to `PRODUCTION_LOG.md`, making every edit auditable and reversible.
- **Resumable across days or weeks**: Run `pergamon status -s <session>` at any point to see exact chapter progress, uncast speakers, cache hits, and the recommended next command.
- **Configurable Git tracking & split storage**: By default (`.gitignore` preset `default`), lightweight JSON scripts and manifests stay in Git while heavy multi-GB audio caches are ignored (or switch via `pergamon gitignore --preset track-masters|track-all`). Pass `--audio-dir /Volumes/ExternalDrive/mybook` at ingest time to keep Git metadata on local SSD and audio caches/masters on an external volume.

### Example Workspace Tree

```text
~/audiobooks/starfall-en/                 # Standalone Git repo for one book session
├── .git/                                 # Local checkpoint history (one commit per stage/repair)
├── .gitignore                            # Managed via `pergamon gitignore` (default / track-masters / track-all)
├── .lock.json                            # Ephemeral PID lock while a synthesis job is running
├── project.json                          # Session metadata (session_id, book_id, title, author, lang, stage)
├── PRODUCTION_LOG.md                     # Chronological production logbook (auto-updated on checkpoints)
├── cover.png                             # Extracted or user-supplied cover art (copied into final_book/)
├── annotated_script.json                 # Canonical flat array of chunks: {speaker, text, instruct}
├── chapter_index.json                    # Monotonic [start_idx, end_idx] chapter boundaries, titles & slugs
├── cast.json                             # Canonical CharacterEntities, voice profiles, DSP & PersonaAliases
├── lexicon.json                          # Verified domain/proper-noun pronunciation & stress overrides
├── cache_manifest.json                   # Per-chapter block counts, durations & assembled MP3 metadata
│
├── source/
│   └── chapters/                         # Extracted plain-text chapters (source of truth for QA gates)
│       ├── ch00.txt
│       ├── ch01.txt
│       └── ...
│
├── auditions/                            # Clickable voice audition WAVs & multi-voice scene previews
│   ├── captain_01_Orus_normal.wav
│   ├── captain_02_Algenib_normal.wav
│   └── preview_ch01_00014_00023.wav
│
├── audio_cache/                          # Inode-isolated (st_nlink == 1) per-block WAV cache
│   ├── ch00/
│   │   ├── block_00000_00001_NARRATOR.wav
│   │   └── ...
│   └── ch01/
│       ├── heading_ch01.wav              # Dedicated spoken chapter heading ("Chapter 1. The Departure.")
│       ├── block_00014_00016_NARRATOR.wav
│       ├── block_00017_00017_CAPTAIN.wav
│       └── ...
│
├── audio_output/                         # Assembled chapter MP3s + exact millisecond block timelines
│   ├── ch00_timeline.json                # Maps every block to [start_ms, end_ms] for `pergamon locate`
│   ├── ch01_timeline.json
│   ├── starfall_ch00_prologue.mp3
│   └── starfall_ch01_the_departure.mp3
│
└── final_book/                           # Release-ready, ID3-verified audiobook album
    └── Jane Doe - Starfall/
        ├── cover.png
        ├── starfall_ch00_prologue.mp3
        └── starfall_ch01_the_departure.mp3
```

### How Surgical Repair Reuses Cached Audio

When you spot a mistake while listening (e.g., wrong speaker or mispronunciation at `14:22` in Chapter 1), Pergamon avoids re-rendering the entire chapter:

```mermaid
flowchart TD
    L["Listener hears issue\nChapter 1 @ 14:22"] --> LOC["pergamon locate -s id --chapter 1 --at 14:22\nReads audio_output/ch01_timeline.json"]
    LOC --> HIT["Exact block & chunk indices\nblock_00017_00017_CAPTAIN.wav"]
    HIT --> MODE{"Does script length change?"}
    MODE -- "No (speaker / text / tombstone)" --> MA["Mode A: pergamon repair ...\nIn-place edit, purges ONLY affected WAV"]
    MODE -- "Yes (insert / split / delete)" --> MB["Mode B: pergamon repair apply-batch\nRebuilds chapter_index + two-phase WAV staging"]
    MA --> SYN["pergamon synthesize --chapter 1\nRenders only missing WAVs; 99% cache hit"]
    MB --> SYN
    SYN --> FIN["pergamon finalize\nValidates ID3v2 + full-album sync"]
```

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
- Optional full-text automatic stress preprocessing (annotating stresses on every word before TTS synthesis to eliminate mispronunciations and homograph errors)

### Cost Estimation & Model Tradeoffs

Run `pergamon inspect path/to/book.epub` before creating a workspace to get a tailored duration and cost projection for your book. Below are empirical and list-rate estimates (~52,000–55,000 characters ≈ 1 audio hour):

| Engine / Model | Approx. Rate per Audio Hour | *Harry Potter 1* (~8.5 h / ~77k words) | *Fellowship of the Ring* (~19 h / ~187k words) | *Lord of the Rings* Trilogy (~54 h / ~480k words) | Status |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Google Gemini 3.8 Flash TTS** (`gemini_direct` / OpenRouter) | **~$0.56 / hr** *(empirically metered)* | ~$4.80 | ~$10.70 | ~$30.50 | Implemented |
| **ElevenLabs (Subscription, ~1M chars/mo)** | ~$0.65–$1.30 / hr *(within monthly cap)* | ~$12–$24 *(1 mo)* | ~$24 *(1–2 mo)* | ~$60 *(3 mo)* | Planned |
| **ElevenLabs (API Pay-as-you-go)** | ~$9.50 / hr *(~$0.18 / 1k chars)* | ~$79 | ~$185 | ~$468 | Planned |
| **Local Offline TTS** (Kokoro / Piper / Qwen3-TTS) | **$0.00 / hr** *(local GPU/NPU)* | $0.00 | $0.00 | $0.00 | Planned |

> **Choosing between Gemini Flash 3.8, ElevenLabs, and Local TTS**
> - **Google Gemini 3.8 Flash TTS** hits the best pay-as-you-go price/quality balance at ~$0.56/hour — no monthly quota caps, predictable linear scaling for epics, and `--backend auto` consumes any monthly Google Gemini API credits first before falling back to OpenRouter. Block-level caching keeps surgical re-renders to pennies.
> - **ElevenLabs Subscription** can also be a **very strong deal depending on book size and input format**: if your cleaned ebook text (after stripping HTML/FB2 markup, footnotes, and front/back matter) fits comfortably inside one monthly character allowance (e.g., ~400k–1M characters, covering most 8–20 hour novels), the effective cost per hour is close to Gemini while offering ElevenLabs' voice library. It mainly becomes expensive if a huge multi-book epic spills across several billing cycles or if you use on-demand pay-as-you-go API pricing.
> - **Local Offline TTS**: Early prototyping started with local models. Running locally is completely free and private — great for zero-cost drafts — though expressive multi-character acting, pacing across long paragraphs, and stress accuracy in morphologically rich languages (Ukrainian, Polish, Russian, etc.) were noticeably lower than frontier cloud models.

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

# Validate UTF-8 ID3 tags, embed cover art, package final_book/, and sync full album
pergamon finalize -s mybook-en --embed-cover --secondary-dir /path/to/archive --dry-run --json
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
