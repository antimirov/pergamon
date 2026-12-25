# Audio Cache Integrity, Repairs & Delivery Sync Playbook

Distilled from **Problems 3, 7, 21–23, 25, 32, 37–38, and 41–45**.

---

## 1. Two Canonical Edit Modes (When to Use Which)
Audio blocks are keyed by canonical global script indices: `audio_cache/chXX/block_{start_idx:05d}_{end_idx:05d}_{SPEAKER}.wav`.

| Situation | Use Mode | Command | Effect on Cache |
| :--- | :--- | :--- | :--- |
| Remove duplicate/spurious chunk | **Mode A: Tombstone (in-place zeroing)** | `pergamon repair tombstone -s <id> --chunk <idx>` | Sets `text=""`, `instruct=""`. `len(script)` unchanged; **zero** downstream shifts. |
| Fix speaker/text/stress of 1 existing chunk | **Mode A: Single-chunk repair** | `pergamon repair speaker\|text -s <id> --chunk <idx> ...` | Purges **only** the affected block WAV(s). |
| Insert missing multi-speaker turns or Variant B `[CHAR]→[NARRATOR]→[CHAR]` splits | **Mode B: Two-Phase Safe Offset Expansion** | `pergamon repair apply-batch -s <id> --plan fixes.json` | Validates all ops first, updates `chapter_index.json` monotonically, **stages/renames** untouched WAVs through a temp dir (`st_nlink == 1`), deletes only modified/superseded blocks. |

---

## 2. Hard Invariants (NEVER Violate)
1. **Strict Ban on Hardlinks & Symlinks (`st_nlink == 1`)**
   - In *Operation Solitude* Ch 03 (~55m29s), `os.link()` mapped block #1136 and block #1140 to the same inode (`79872840`), repeating Joanna's angry line twice and erasing her reply. An inode audit uncovered **70 corrupted hardlinked blocks** across Ch 00–10.
   - **Rule**: Every WAV inside `audio_cache/` MUST be an independent file (`st_nlink == 1`, zero symlinks, zero shared inodes).
2. **Always Check Orphan WAVs & MD5 Duplicates (`pergamon cache-audit --check-md5`)**
   - Legacy passes left **581 orphaned zombie WAVs** in `ch00..ch12` and an exact audio clone at Ch 03 `#1109` (identical MD5 to `#1113`).
   - Run `--purge-orphans` only after confirming expected blocks match the current `annotated_script.json` + `chapter_index.json`.
3. **Never Forget `heading_chXX.wav` When Re-Casting Narrator**
   - Spoken headings (`Глава десятая...`) are stored as `heading_chXX.wav`, NOT `block_*_NARRATOR.wav`.
   - Purging only `block_*_NARRATOR.wav` left Ch 01–10 headings speaking in the *old* narrator voice (`Riko`) while the chapter body spoke in `Algieba` (Problem 25)!
4. **Always Check CPS / Duration Bounds**
   - Standard speech audit catches corrupted/truncated/looped renders:
     - Hard corruption / mismatch: `audit_chapter_cache` flags `dur < est_sec * 0.35` or (`dur > est_sec * 4.0 and dur > 5.0`).
     - Strict production sweep: verify `6.0 <= CPS <= 26.0` on all blocks with `>= 40` chars (0 outliers across all 7,588 blocks of *Operation Solitude*!).
   - Also check `tiny_files` (`< 4 KB`) separately from invalid RIFF headers (`<= 100` bytes).
5. **Selective Lexicon Cache Refresh**
   - When adding or correcting a pronunciation rule, NEVER nuke entire chapters. Use `pergamon lexicon refresh --terms "..." --chapters 0..10` to invalidate only matching blocks (e.g., 134 of 1,550 blocks in *Operation Solitude* — saving >90% of TTS cost).

---

## 3. Two-Phase Safe WAV Rename Protocol (Why Staging Is Mandatory)
When shifting indices (e.g., inserting +358 chunks across Ch 02–43), renaming files directly in-place (`os.rename(old, new)`) risks **overwriting** another valid block whose old name happens to equal the new name of an earlier block!
Always:
1. Fingerprint every old block by `(speaker, text, instruct)` tuple of its constituent chunks.
2. Compute exact new `block_XXXXX_YYYYY_SPEAKER.wav` filenames from `group_consecutive_chunks`.
3. **Phase 1**: Verify `st_nlink == 1`, then move every renamed WAV into a clean temp staging directory.
4. Delete superseded/invalidated old WAVs whose `(speaker, text, instruct)` changed.
5. **Phase 2**: Move staged WAVs into `audio_cache/chXX/`, asserting `not dst.exists()` on every move.
6. Re-audit `expected_filenames - actual_filenames == missing_to_render` and `actual_filenames - expected_filenames == 0`!

---

## 4. Packaging & External SMB/Drive Full-Album Sync (`pergamon finalize`)
- **Full-Album Sync Bug (Problem 32)**: Passing `--chapters 11` to a script that creates a date-suffixed backup directory (`..._2026-10-14/`) previously left that backup folder with *only* Chapter 11 instead of all 12 chapters!
  - **Rule**: `pergamon finalize` may filter local assembly checks, **but external/secondary directory sync MUST always mirror the entire album** (all finalized MP3s + `cover.png`).
- **macOS SMB Quirks**:
  - Use `shutil.copyfile`, never `shutil.copy2` (SMB rejects `copystat` / `chflags`).
  - Handle NFC vs. NFD Unicode normalization when matching Cyrillic folder names on SMB volumes.
- **ID3v2 Metadata Audit**: Verify UTF-8 `artist`, `album_artist`, `album`, `title`, `track` (`X/N`), and `genre` on **every** MP3 (`tag_problems == 0`).
- **Byte-Size Parity Check**: Ignore `.DS_Store`, assert `local_file_count == remote_file_count` and every filename matches in exact byte size.

---

## 5. Timestamp-to-Chunk Repair Loop
When the listener reports an issue (*"In Ch 6 around 14:22 the word sounds wrong"*):
1. `pergamon locate -s <id> --chapter 6 --at 14:22 --json`
2. Present the exact clickable WAV link + surrounding chunks (`previous_block`, `next_block`).
3. If testing prosody/punctuation variants, render candidates to `auditions/` first and get producer approval via clickable `file://` links.
4. Apply `pergamon repair text|speaker|tombstone`, re-render ONLY that chapter's missing block(s) with `pergamon synthesize --chapter 6`, audit cache, run `pergamon finalize`, and log the event in `PRODUCTION_LOG.md`.
