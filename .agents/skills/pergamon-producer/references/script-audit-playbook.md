# Script Audit & Multi-Pass EPUB Verification Playbook

Distilled from **Problems 1–2, 4, 10, 12, 14–15, 19, 21–22, 34, 39–40, 42–43, and 45–46** on *Operation Solitude* (44 chapters, 13,755 chunks, 254k words).

## Why One Pass Is Never Enough
On a full novel, LLM annotation silently introduces defects that break story comprehension even when JSON syntax is valid:
- **Dropped lines & paragraphs**: Entire replies, scene transitions, or even the final sentence of the novel (Ch 42 ending) disappeared during chunking.
- **Hallucinations & meaning inversions**: Real catches from our *second* and *third* passes included:
  - Plot-changing swap: *"координаты базы противника?"* instead of EPUB's *"координаты Земли?"* (Ch 38).
  - Inverted order: *"Транспорты пойдут первыми."* instead of *"Транспорты остаются здесь."* (Ch 28).
  - Negation drop: *"Садисту требовался ответ..."* instead of *"Не то чтобы Садисту требовался ответ..."* (Ch 26).
  - Wrong addressee: *"Джоанна, ты свободна?"* instead of *"Боб, ты свободен?"* (Ch 27).
  - Invented dialogue lines absent from EPUB (*"Прости, я просто... я просто..."*, *"Салют, Дерек Каллаган."*).
- **Swallowed dialogue & narrator leaks**: Character lines trapped inside `NARRATOR`, or 3rd-person narrator prose speaking in a character's voice.
- **Stripped author verbs**: Earlier naive tag-scrubbing removed verbs like *взревел*, *завопил*, *рявкнул*, leaving broken verbless fragments (*"Бразраар и его лицо налилось кровью."*).
- **Scrambled chapter boundaries**: `chapter_index.json` drifted `-4..-76` chunks relative to EPUB HTML (Ch 09–43).

**Iron Rule**: Run a **full post-edit re-scan** AFTER every repair pass, BEFORE spending TTS credits on unrendered chapters.

---

## Mandatory 7-Check Audit Checklist (`pergamon verify --check-cast --epub <file> --strict`)

1. **Hygiene (Zero Tolerance)**
   - `prompt_leaks`: `"response was cut"`, `"system:"`, `"assistant:"`, `"instituct"`, `"//---"`, phonetic English spills (`"ти-эйч-и"`).
   - `mojibake_chunks`: Hangul/CJK glitches (`[\uAC00-\uD7AF]`) or broken replacement chars (`\ufffd`).
   - `mixed_script_tokens`: Cyrillic+Latin fused inside one token (e.g. `НВ-13` with Latin `B`/`H`, or `дженнings`).
   - `json_leak_chunks`: `"speaker"`, `"text"`, `"instruct"`, ```` ``` ````, `{`, `}` leaking into spoken text.
   - `orphan_punctuation_chunks`: chunks containing only dashes, commas, quotes, or brackets.
   - `unknown_speakers`: zero `UNKNOWN` / `UNKNOWN SPEAKER` / `НЕИЗВЕСТНЫЙ` left unresolved.
2. **Chapter Boundary Alignment (`pergamon script realign-index`)**
   - Verify each chapter's opening anchor matches EPUB chapter openings monotonically before running coverage or synthesis.
3. **EPUB Sentence Coverage (`missing_source_sentences` / `TRUE_GAPS`)**
   - Normalized 3-gram + cross-chunk exact substring containment (`cov < 0.70`, `uncov >= 2`).
   - Triage every flag into:
     - **Fix**: missing spoken reply, plot clue, action beat, thought, closing sentence, vivid author tag.
     - **Skip**: false positive from TTS acronym/number expansion (`P-8 → Пи восемь`, `500 м/п → 500 морских пехотинцев`), EPUB footnote glue (`треугольником34и`), cross-speaker splits already verbatim in script, or bare 2-word tags (*«сказал он»*) implied by voice switching.
4. **Hallucination / Paraphrase Check (`low_source_overlap_chunks` / `LOW_EPUB`)**
   - Any script chunk (`>= 5` words) with `< 0.50` normalized 3-gram overlap vs. the source chapter is suspect.
   - Restore verbatim EPUB text or delete pure LLM-invented fluff. Ignore harmless TTS expansions (`Джи-Эф тридцать четыре`, `А-Эл-Эс`).
5. **Duplicates & Ordering (`duplicate_overlaps`, `same_chapter_duplicates`, `monotonicity_anomalies`)**
   - Fix accidental duplicates (especially reversed-speaker early duplicates).
   - Keep **intentional** verbatim EPUB callbacks (e.g., flashforward openings, parallel-timeline headers). Verify against EPUB before deleting!
6. **Dialogue / Narration Separation (`self_mentions`, `narrator_quoted_dialogue`, `weird_punctuation_chunks`)**
   - Characters NEVER narrate themselves in 3rd person.
   - Inspect quoted passages inside `NARRATOR` containing `?`, `!`, or `>= 55` chars: separate genuine trapped speech from internal thoughts/book titles/unpaired curly-ASCII quotes.
   - Inspect single-dash broken fragments (`", – <lowercase>"`) and verbless narrator chunks.
7. **Variant B Studio Action-Tag Splitting (CRITICAL)**
   - Never blindly strip embedded author actions, gestures, or plot props (*«– протянула Анни мужу цилиндрик –»*, *«– показал на консоль... –»*).
   - Always split into `[CHARACTER] → [NARRATOR] → [CHARACTER]` so the narrator reads the physical action and the character reads only direct speech.

---

## Context-Aware Attribution Traps
- **Rank/title collisions**: A word like `"майор"` in prose can describe a protagonist's former rank (Major Rayker) rather than a separate garrison `"МАЙОР"`.
- **Species/planet nouns**: Never assign generic species labels (`РЭКН`) to named characters (Rayker) unless they truly are unnamed background extras.
- **Characters reading aloud**: Letters, brochures, radio bulletins, and orders read aloud by a character belong to the **reader**, NOT `NARRATOR`.
- **Two-character exchanges**: Always verify addressee vs. responder continuity (*"Джоанна, ты свободна?"* right before `BOB` replies signals a likely bug — check EPUB).

---

## Parallel Subagent Workflow for Large Books (200+ Flags)
When a book audit returns >50 flagged items, do NOT try to verify all 40 chapters in one overflowing context:
1. Extract numbered EPUB paragraphs (`[EP000] ...`) into `scratch/epub_chapters/chXX.txt` and current script chunks (`[#idx] SPEAKER: text`) into `scratch/script_chapters/chXX.txt`.
2. Split flagged items into 4 balanced chapter bundles (~6–8 chapters each).
3. Spawn parallel read-only `research` verifiers. Instruct them strictly:
   - Ignore stale `#idx` from older logs — ALWAYS match by text inside the current `script_chapters/chXX.txt`.
   - Emit compact one-line JSON ops (`replace_chunk`, `split_chunk`, `insert_before`, `insert_after`, `delete_chunk`) with a unique 20–40 char `match` substring.
   - Skip already-fixed items so no duplicate text is introduced.
4. Validate 100% of `match` substrings, chapter boundaries, single-core-op-per-idx, and speaker registration in Python BEFORE applying.
5. Apply with `pergamon repair apply-batch --plan fixes.json` (updates `chapter_index.json` and safely shifts cached WAVs).
6. **Re-scan immediately** after applying and verify that `TRUE_GAPS`, `LOW_EPUB`, `WEIRD_DASH`, `MIXED_SCRIPT`, `JSON_LEAKS`, `ADJ_EXACT_DUPS`, and `UNKNOWN_SPKS` drop cleanly to ~0.
