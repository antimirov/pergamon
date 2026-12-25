# Backends, Cost Economics & Batch Orchestration Playbook

Distilled from **Problems 6, 24, 29–30, 41, and 47–52**.

---

## 1. Provider Priority & Fallback Chain
1. **TTS Primary — Direct Google Gemini API (`gemini_direct`, `GEMINI_API_KEY`)**:
   - Endpoint: `POST https://generativelanguage.googleapis.com/v1beta/interactions`
   - Default model: `gemini-3.8-flash-tts` (returns complete 24 kHz mono 16-bit PCM WAV).
   - Proven across **6,027 consecutive production calls** on *Operation Solitude* with `0` failures and `0` fallbacks.
   - Use `gemini-3.8-flash-lite-tts` for low-cost draft renders or large audition sweeps.
2. **TTS Fallback — OpenRouter Audio (`openrouter_audio`, `OPENROUTER_API_KEY`)**:
   - Trigger automatically ONLY on HTTP `402`/`403` or `429` messages containing `"billing"` / `"credit"`.
   - For transient rate-limit `429` or `90 s` read timeouts, apply exponential backoff (`3s → 6s → 12s`) and retry before falling back on that single block.
   - OpenRouter also handles HTTP `502 "empty audio stream"` by recursively splitting long blocks into sub-sentences (`<= 220` chars) with `180 ms` silence joins.
3. **Deep Reasoning / Attribution Offload — `ask-gemini` (Web Subscription, $0.00)**:
   - Ideal for ambiguous speaker attribution (e.g. Rayker vs. Major, Snegov vs. Stark) or second-opinion script QA when API tokens are tight.
   - Run **sequentially only** (parallel bursts risk CAPTCHAs) and reset ephemeral sessions (`--reset`) immediately after use.
4. **Never Print API Keys**: Resolve secrets from environment → `workdir/.env` → `~/.config/pergamon/.env`. Never log secret values.

---

## 2. Billing Calibration & Asset Preservation
- **Calibrate Before Bulk Re-Voicing**:
  - When changing a major voice (like recasting the narrator), re-render **only 2 chapters first** (Ch 00–01) and check the actual billing dashboard (`$0.73` calibrated estimate → `$4.63` actual across Ch 00–10 / 8.2 hours, **within 2% accuracy**!).
  - Empirical baseline rate (OpenRouter Flash 3.8): `~$0.000157 / sec` of synthesized audio (`~$0.56 / audio hour`, `~14 chars/sec`).
- **Protect Paid Audio in Local Git (`pergamon gitignore`)**:
  - `default`: tracks scripts/configs/logs (~3 MB), ignores audio.
  - `track-masters`: tracks `final_book/` MP3s and `auditions/`.
  - `track-all`: tracks **every** raw WAV block in local Git so paid renders are never lost to accidental cleanup.
- **STRICT BAN ON `git push`**: Always commit checkpoints locally inside the book workspace (and never push to remotes unless explicitly instructed by the user).
- **Series Continuity (`--inherit`)**: For Book 2+, run `pergamon ingest book2.epub --id series-2 --inherit series-1` to inherit every locked voice actor, DSP profile, alias graph, and verified lexicon rule with `line_count=0`.

---

## 3. Production Batching Protocol (Full-Book Runs)
For a 20–45 chapter novel, never fire all chapters in one blind 3-hour command without checkpoints:
1. Pre-flight check: verify zero stale `.lock.json` files, empty/valid caches, and mounted backup volume (`/Volumes/...`).
2. Group into **5-chapter batches** (~900–1,150 blocks, ~25–31 min per batch at `concurrency=4`).
3. After **every** batch finishes:
   - Inspect logs for `google=` vs `openrouter=` counts, timeouts, retries, and `failed=0`.
   - Run `pergamon cache-audit --chapters X..Y --check-md5` (assert `miss=0`, `extra/orphans=0`, `corr=0`, `hl=0`, `dup_md5=0`, `CPS outliers=0`, headings present).
   - Run `pergamon finalize` (full-album ID3 verification + SMB/external sync).
   - Append a numbered **`Problem XX`** entry to `PRODUCTION_LOG.md` (symptom/request, root cause, exact resolution, verification numbers, commit hash).
   - Create a clean local Git commit in the book workspace **before** launching the next batch (never run `git add -A` while the next batch is actively writing WAVs!).
4. After the final chapter completes:
   - Run a **full-book audit across all chapters `0..N-1`**, `pergamon finalize` on all MP3s + `cover.png`, and byte-size parity verification against the backup volume.
