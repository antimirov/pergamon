# Voice Casting, DSP Profiles & Prosody Playbook

Distilled from **Problems 8, 12, 14–20, 24, 26, 28, 35–37, and 45** plus Gemini 3.8 TTS best practices.

---

## 1. Cast Integrity Rules (Zero Regressions)
- **Zero Narrator Voice Overlap**: The narrator's `voice_id` (e.g., `Algieba`) MUST remain 100% exclusive to `NARRATOR`. Run `cast.find_voice_overlaps()` before every synthesis batch.
- **Alias & Entity Voice Parity**: Whenever a character has multiple tags (`РАЙТЭГГ` vs. `ПОЛКОВНИК РАЙТАГГ`, `СНЕГОВ` vs. `ИГОРЬ` vs. `ТРЕНЕР`, `ДЖЕННИНГС` vs. `БОБ`, `АННИ` vs. `АНЯ` vs. `АНИ`), merge them into ONE canonical `CharacterEntity` so they never switch voice actors mid-book (`Fenrir` vs. `Puck` happened in Ch 37 before Problem 45!).
- **Gender Verification**: Always verify perceived gender before locking voices (prevents female voices like `Zephyr`/`Gacrux`/`Callirrhoe` landing on male characters or vice versa).
- **Case-Collision Guard on Legacy Imports**: When migrating legacy JSONs (e.g. `"ДИК": Enzo` and stale `"Дик": Puck`), never let secondary lowercase/alias keys overwrite an already-registered canonical entity ID (`if eid in registry.entities: continue`).

---

## 2. Gemini 3.8 TTS Directivity & Extended Voice Library
1. **Extended Voice Library (`pergamon voices list` / `GET /v1beta/voices`)**:
   - Do NOT limit casting to the 30 prebuilt studio voices (`Algieba`, `Enceladus`, `Kore`, etc.).
   - Filter hundreds of voices by `language_code`, `gender`, `pitch` (`low`/`medium`/`high`), `contexts` (`Audiobook`, `Conversational`), `type` (`prebuilt`/`prompted`/`replicated`), and `search`.
2. **Voice Design & Voice Remixing (`POST /v1beta/voices`, `type="prompted"`)**:
   - Prefer persistent custom `voice_...` IDs created from natural-language descriptions — or remixed from `prompted.base_voice` — instead of extreme DSP pitch shifts when crafting distinctive ages, gritty veterans, sinister officials, or cosmic beings (up to 200 stored voices/project, 1-year rolling TTL).
3. **Structured `speech_metadata.style` vs. Inline Vocal Tags**:
   - Keep `text` strictly as the verbatim transcript plus point-in-time human vocalizations in angle brackets: `<laugh>`, `<sigh>`, `<cough>`, `<breath>`, `<short pause>`. Avoid non-vocal SFX tags (applause, gunshots).
   - Pass sustained acting, emotion, pacing, and prosody directions (from `instruct`, e.g., `"whispering"`, `"sarcastic, dry"`, `"out of breath"`, `"measured, slow"`) via `annotations: [{"type": "speech_metadata", "style": "..."}]` — **never** embed stage directions as plain text.
   - For multi-speaker requests, pass one `content` item per turn with `speech_metadata.speaker` instead of `Speaker: ...` prefixes.

---

## 3. Acoustic & DSP Guidelines (Tested on Phone & Laptop Speakers)
- **Avoid low-end buzz/distortion**: Do NOT stack harsh `<320 Hz` boosts or `tanh` saturation. Clean warmth shelf (`<350 Hz`, `+2.5 dB` for broadcast narrator) + moderate upper-mid presence (`900–2800 Hz`, `+3.0 dB` for barking guards/officers) translates cleanly across headphones, phones, and laptops.
- **Tactical Radio vs. Crisp Helmet**:
  - Gentle single-pole bandpass (`350–3200 Hz`) often sounds too subtle on cockpit calls.
  - Use `crisp_helmet=True` (steep 4-pole 24 dB/oct `480–2500 Hz` bandpass + `+5 dB` mid presence at `1200–2200 Hz`) for authentic pressurized fighter-pilot helmet comms.
- **Other Modalities**: `INTERCOM` (`300–3600 Hz`), `TELEPATHY` (`+55 ms` high-passed shimmer at `-11 dB`), `WHISPER` (`HP 250 Hz`, gentle level), `MEGAPHONE` (`4-pole 550–2800 Hz`).
- **Dual Simultaneous Speakers (`A И B` / `A AND B`)**: Render independently, mix with `40 ms` choral offset (`-1.5 dB` secondary voice).
- **Short-Utterance RMS Leveling**: Replies `<= 2.0 s` (*"Давай."*, *"Есть."*, *"Слушаюсь."*) often render as quiet whispers; auto-normalize to `-20 dBFS` (clamped `[-6, +9] dB`) with `-1.0 dBFS` peak ceiling.

---

## 4. Russian Prosody, Stress & One-Word Dialogue Rules
Because stateless TTS calls synthesize each block without surrounding paragraph memory, apply these faithful, **zero-word-insertion** tricks when auditioning problem lines:

| Failure Mode | Symptom | Fix (Author Vocabulary Preserved) |
| :--- | :--- | :--- |
| **Isolated 1-word announcer tone** | `Джоанна.` sounds like reading a roster | Add dialogue dash + ellipsis: `— Джоанна...` |
| **English phonology hijack** | `Джоанна...` read as American *"Joanna"* | Combine dialogue dash + acute stress `\u0301`: `— Джоа́нна...` |
| **French vowel drift in names** | `Джоан` read as *"Жоан"* | Hyphenate syllable break for TTS only: `Джо-ан` |
| **Metallic ellipsis vowel stretch** | `— Ну...` stretches vowel synthetically | Use dialogue dash + crisp period: `— Ну.` |
| **Trailing sigh / rising question pitch** | `Учили...` sounds inquisitive instead of deflated | Switch to period: `— Учили.` |
| **Abrupt ending on interrupted line** | `Помоги` mumbled; `Помоги!` screams | Trailing comma keeps continuation pitch: `— Помоги,` |
| **Involuntary mid-phrase stutter** | Pause between `там` and `проверять` | Join with non-breaking space: `там\u00A0проверять` |
| **Participial clause cadence break** | Prolonged drop/breath before `постепенно набирая` | Replace comma after capitalized noun with em-dash (` – постепенно`) |
| **Unstressed lowercase conjunction start** | `А справишься?` starts too cold/loud | Lowercase starter (`а справишься?`) when mid-thought |
| **Dangling dialogue with no punctuation** | `Дик, милый` clips abruptly | Restore trailing ellipsis (`Дик, милый...`) |

### Stress Lexicon Rules (`pergamon lexicon`)
- Mark stressed vowels in uppercase (`элАниум`, `Эрсмены`, `СнЕгов`, `командОр`, `гЕйген`, `АсмодЭй`, `пУльт`, `рЭкн`, `хАк`, `тАкр`).
- **Critical Python bug to avoid**: Never call `word.capitalize()` on stressed replacements (`"командОр".capitalize()` produces `"Командор"` and **destroys** internal stress caps). Always use `s[0].upper() + s[1:]`.
- **Acronyms with Russian inflections**: Use `--exact-case` + suffix capture (`\bТАКР([а-яёА-ЯЁ]*)\b` → `тАкр\1`) so TTS reads *тАкр / тАкры / тАкров* instead of spelling out *«Тэ-А-Ка-Эр»*.
- Always ask the producer via `ask_question` with sentence context before locking ambiguous proper-noun stresses.
- **Mandatory Russian `ё`-fication & Pre-TTS Stress Preprocessing**:
  - `RussianLanguagePack` automatically restores unambiguous `ё` across `-ённо/-ённый` participles (`недоумённо`, `удивлённо`, `напряжённо`), motion/carry verbs (`пришёл`, `произнёс`, `прочёл`), and high-frequency vocabulary (`pergamon/languages/ru/yo_dict.py`) before every TTS call.
  - Use `--stress-mode off|homographs|full` (and `--stress-style acute|upper`) on `pergamon preview` / `pergamon synthesize` to A/B test full-word stress preprocessing (automatically leverages `ruaccent` when installed, with a zero-dependency built-in fallback).
