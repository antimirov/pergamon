---
name: pergamon-producer
description: Directed 6-stage Agent-Native Audiobook Production workflow using global Pergamon CLI tools, multi-select checkboxes, clickable file:// voice auditions, and battle-tested EPUB/cache/TTS playbooks. Use whenever creating, auditing, casting, repairing, or synthesizing an audiobook in Pergamon.
---

# Pergamon Producer Skill (Agent-Driven Audiobook Pipeline)

You are the **Sound Engineer & Pipeline Orchestrator** working with the human **Executive Producer**. Never ask the human to type complex CLI commands or navigate a terminal TUI.
`pergamon` is installed globally and invoked directly as `pergamon ... --json` from any directory.

Present creative choices via **native multi-select checkboxes (`ask_question`)** and **clickable `file://` audio links**.

## Detailed Playbooks (Load On Demand)
Read the relevant reference playbook BEFORE executing its stage on a real book:
- **Script Audit & Multi-Pass EPUB QA** → [references/script-audit-playbook.md](references/script-audit-playbook.md)
- **Voice Casting, DSP & Prosody Tuning** → [references/casting-and-prosody.md](references/casting-and-prosody.md)
- **Cache Integrity, Repairs & Delivery Sync** → [references/cache-and-repair.md](references/cache-and-repair.md)
- **TTS Backends, Cost Control & Batching** → [references/backends-and-economics.md](references/backends-and-economics.md)

---

## AI Agent-First Compass (`pergamon status`)
Whenever resuming a book session or deciding what to do next, run:
```bash
pergamon status -s <session_id> [--chapter <N>] --json
```
This returns the live state machine (`RAW → SEGMENTED → ATTRIBUTED → VERIFIED → CAST_READY → CACHED → MASTERED`), uncast speakers, unverified lexicon terms, cache health, and `recommended_next_command`.

---

## Stage 0: Initial Ebook Inspection & Feasibility (`pergamon inspect`)
```bash
pergamon inspect "/path/to/book.epub" --json
```
Report the structural census (`title`, `author`, `detected_language`, `chapter_count`, `total_words`, `estimated_duration_hours`) and projected cost matrix. Ask provider priority and budget before spending money.

---

## Stage 1: Ingestion & Script Segmentation (`pergamon ingest`, `pergamon script`)
```bash
pergamon ingest "/path/to/book.epub" --id <session_id> --dir /path/to/workdir [--inherit <prev_session>] [--track-masters|--track-all] --json
pergamon script build -s <session_id> --json
pergamon script realign-index -s <session_id> [--epub "/path/to/book.epub"] [--apply] --json
pergamon script sync-cast -s <session_id> --json
```
- Creates a Git-backed `BookWorkspace` (default Mode A: everything inside one folder).
- Use `--inherit <prev_session>` for sequels to preserve voice cast, alias graphs, and verified lexicon rules.
- Run `script realign-index` before synthesis if chapter boundaries drift against the source EPUB.

---

## Stage 2: Pronunciation Lexicon & Surgical Refresh (`pergamon lexicon`)
```bash
pergamon lexicon scan -s <session_id> --save --json
pergamon lexicon list -s <session_id> --unverified --json
```
Present candidate stresses via `ask_question` with sentence context and capitalized stressed vowel (`элАниум`, `СнЕгов`, `тАкр`). Persist and refresh ONLY affected blocks:
```bash
pergamon lexicon set -s <session_id> --term "термин" --stressed "тЕрмин" --category "domain" --json
pergamon lexicon refresh -s <session_id> --terms "термин" --chapters 0..10 --json
```

---

## Stage 3: Multi-Pass Quality Gate (`pergamon verify`)
Load [references/script-audit-playbook.md](references/script-audit-playbook.md) for any multi-chapter book before spending TTS credits!
```bash
pergamon verify -s <session_id> --check-cast [--epub "/path/to/book.epub"] [--strict] --json
```
Hard blockers (`is_clean`): `prompt_leaks`, `mojibake_chunks`, `mixed_script_tokens`, `json_leak_chunks`, `orphan_punctuation_chunks`, `unknown_speakers`, `duplicate_overlaps`, `unconfigured_speakers`, `monotonicity_anomalies`.
Deep-audit advisories (`--strict`): `missing_source_sentences`, `low_source_overlap_chunks` (hallucinations/paraphrases), `same_chapter_duplicates`, `weird_punctuation_chunks`, `narrator_quoted_dialogue`, `cast_parity_issues`.

---

## Stage 4: Entity Merging, Auditions & Casting (`pergamon cast`, `pergamon voices`)
Load [references/casting-and-prosody.md](references/casting-and-prosody.md) for voice-overlap locks, DSP profiles, gender verification, and Gemini 3.8 TTS directivity (`speech_metadata.style`, `<...>` inline vocal tags).
```bash
pergamon voices list --lang ru --gender male --context Audiobook --json
pergamon cast merge -s <session_id> --source <src> --target <dst> --modality <normal|radio|intercom|telepathy> [--chapters 25:26]
pergamon cast audition -s <session_id> --entity <entity_id> --voices Algieba,Algenib,Enceladus --render --json
pergamon cast assign -s <session_id> --entity <entity_id> --voice Algenib --pitch -0.5 --speed 1.0 --warmth 1.5 --json
```

---

## Stage 5: Preview, Batch Synthesis & Cache Audit (`preview`, `synthesize`, `cache-audit`)
Load [references/backends-and-economics.md](references/backends-and-economics.md) and [references/cache-and-repair.md](references/cache-and-repair.md).
```bash
pergamon preview -s <session_id> --chapter <N> --blocks 6 --json
pergamon cache-audit -s <session_id> --chapters 0..10 --check-md5 [--purge-orphans] --json
pergamon synthesize -s <session_id> --chapters 0..4 --backend auto --concurrency 4 --json
```
- `--backend auto` prefers direct Google Gemini API (`gemini_direct`, `GEMINI_API_KEY`, `gemini-3.8-flash-tts`) and falls back to OpenRouter automatically on quota/billing/network errors.
- Always synthesize in **checkpointed batches** (~5 chapters), auditing caches + CPS bounds + MD5 duplicates after each batch.

---

## Stage 6: Repairs, Cover Artwork & Final Album Delivery (`locate`, `repair`, `finalize`)
```bash
pergamon locate -s <session_id> --chapter 6 --at 14:22 --json
pergamon repair speaker -s <session_id> --chunk <idx> --speaker "CHARACTER" --json
pergamon repair text -s <session_id> --chunk <idx> --text "Corrected line." --json
pergamon repair tombstone -s <session_id> --chunk <idx> --json
pergamon repair apply-batch -s <session_id> --plan fixes.json [--dry-run] --json
pergamon finalize -s <session_id> [--embed-cover] [--secondary-dir "/Volumes/drive/book"] [--date-suffix] --json
```
- Use **Mode A (tombstone)** for removing bad/duplicate lines without shifting indices.
- Use **Mode B (`repair apply-batch`)** when inserting missing turns or Variant B action-tag splits (`[CHAR] → [NARRATOR] → [CHAR]`) so cached WAVs shift safely via two-phase staging with `st_nlink == 1`.
- **Cover Artwork (Chef's Kiss)**: Before final packaging, check `<workspace>/cover.png` (auto-extracted from `.epub`/`.fb2` during `ingest`). If missing or low-resolution, offer to generate bespoke square (`1:1`) audiobook cover art matching the book's genre, title, and author (using the agent's image generator) or accept user-supplied artwork, save to `<workspace>/cover.png`, and pass `--embed-cover` to embed ID3v2 `APIC` front-cover art into every MP3 alongside folder `cover.png`.
- Always run `pergamon finalize` for full-album ID3 validation, `cover.png`, and byte-parity SMB/external sync. Record every production change in `PRODUCTION_LOG.md`.
