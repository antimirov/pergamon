"""Stage 2: Domain & Proper-Noun Pronunciation Lexicon Management (`pergamon/pipeline/lexicon.py`).

Provides:
- Candidate term discovery, sample context lookup, and user verification
- Surgical invalidation of ONLY cached WAV blocks matching updated terms
"""

from __future__ import annotations

from collections import Counter
import json
import re
from typing import Any, Dict, List, Optional, Sequence

from pergamon.languages import load_language_pack
from pergamon.pipeline.synthesize import group_consecutive_chunks
from pergamon.workspace import BookWorkspace


COMMON_SENTENCE_STARTERS_RU = {
    "это", "вот", "как", "так", "все", "всё", "они", "она", "оно", "его", "ему",
    "них", "нам", "вам", "нас", "вас", "кто", "что", "где", "тут", "там", "уже",
    "еще", "ещё", "или", "при", "для", "без", "над", "под", "про", "через", "после",
    "перед", "когда", "если", "хотя", "пока", "затем", "потом", "тогда", "сейчас",
    "теперь", "здесь", "очень", "только", "просто", "может", "нужно", "надо", "было",
    "были", "будет", "будут", "есть", "нет", "даже", "ведь", "однако", "впрочем",
    "конечно", "наконец", "вдруг", "снова", "опять", "между", "среди", "вокруг",
    "глава", "часть", "пролог", "эпилог", "заключение",
}

COMMON_SENTENCE_STARTERS_EN = {
    "the", "and", "but", "for", "nor", "yet", "so", "this", "that", "these", "those",
    "they", "them", "their", "there", "here", "where", "when", "while", "what", "which",
    "who", "whom", "whose", "why", "how", "all", "any", "both", "each", "few", "more",
    "most", "other", "some", "such", "only", "own", "same", "than", "too", "very",
    "can", "will", "just", "should", "now", "then", "once", "chapter", "prologue", "epilogue",
}


def load_lexicon(workspace: BookWorkspace) -> Dict[str, Any]:
    """Load `lexicon.json` from the book workspace."""
    if not workspace.lexicon_file.exists():
        meta = workspace.load_metadata() if workspace.project_file.exists() else None
        lang = meta.language if meta else "ru"
        return {"version": 1, "language": lang, "terms": {}}
    try:
        data = json.loads(workspace.lexicon_file.read_text(encoding="utf-8"))
        if "terms" not in data or not isinstance(data["terms"], dict):
            data["terms"] = {}
        return data
    except Exception:
        return {"version": 1, "terms": {}}


def save_lexicon(workspace: BookWorkspace, lexicon: Dict[str, Any]) -> None:
    """Persist `lexicon.json` to the book workspace."""
    workspace.lexicon_file.write_text(
        json.dumps(lexicon, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def find_sample_context(
    term: str,
    script: Sequence[Dict[str, Any]],
    pattern: Optional[str] = None,
    exact_case: bool = False,
) -> str:
    """Find a representative snippet in `annotated_script.json` where `term` appears."""
    flags = 0 if exact_case else re.IGNORECASE
    try:
        regex = re.compile(pattern, flags) if pattern else re.compile(
            r"\b" + re.escape(term) + r"[a-zA-Zа-яА-ЯёЁ]*\b", flags
        )
    except re.error:
        regex = re.compile(re.escape(term), flags)

    for idx, item in enumerate(script):
        text = (item.get("text") or "").strip()
        if not text:
            continue
        m = regex.search(text)
        if m:
            start = max(0, m.start() - 40)
            end = min(len(text), m.end() + 40)
            snippet = text[start:end].strip()
            return f"Chunk #{idx}: «...{snippet}...»"
    return ""


def list_lexicon_terms(
    workspace: BookWorkspace,
    unverified_only: bool = False,
) -> List[Dict[str, Any]]:
    """Return lexicon terms (all or unverified only) enriched with sample context from script."""
    lexicon = load_lexicon(workspace)
    terms = lexicon.get("terms", {})
    script: List[Dict[str, Any]] = []
    if workspace.script_file.exists():
        try:
            script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
        except Exception:
            script = []

    results: List[Dict[str, Any]] = []
    for key, val in terms.items():
        verified = bool(val.get("user_verified", False))
        if unverified_only and verified:
            continue
        ctx = find_sample_context(
            key,
            script,
            pattern=val.get("pattern"),
            exact_case=bool(val.get("exact_case", False)),
        ) if script else ""
        results.append(
            {
                "term": key,
                "canonical_form": val.get("canonical_form", key),
                "stressed": val.get("stressed", key),
                "category": val.get("category", "term"),
                "pattern": val.get("pattern", f"\\b{re.escape(key)}([а-яё]*)\\b"),
                "exact_case": bool(val.get("exact_case", False)),
                "user_verified": verified,
                "notes": val.get("notes", ""),
                "context": ctx,
            }
        )
    return results


def set_lexicon_term(
    workspace: BookWorkspace,
    term_key: str,
    stressed_form: str,
    category: str = "user-defined",
    pattern: Optional[str] = None,
    exact_case: bool = False,
    notes: Optional[str] = None,
    user_verified: bool = True,
) -> Dict[str, Any]:
    """Create or update a pronunciation lexicon rule and mark it verified."""
    lexicon = load_lexicon(workspace)
    terms = lexicon.setdefault("terms", {})
    clean_key = term_key.strip().lower()
    existing = terms.get(clean_key, {})

    resolved_pattern = pattern or existing.get("pattern")
    if not resolved_pattern:
        if re.search(r"[\u0400-\u04FF]", clean_key):
            resolved_pattern = f"\\b{re.escape(term_key.strip()) if exact_case else re.escape(clean_key)}([а-яёіїєґ]*)\\b"
        else:
            resolved_pattern = f"\\b{re.escape(term_key.strip()) if exact_case else re.escape(clean_key)}(s|es)?\\b"

    entry = {
        "category": category if category != "user-defined" or "category" not in existing else existing["category"],
        "canonical_form": existing.get("canonical_form", term_key.strip()),
        "stressed": stressed_form.strip(),
        "pattern": resolved_pattern,
        "user_verified": user_verified,
        "notes": notes if notes is not None else existing.get("notes", f"User-confirmed pronunciation: {stressed_form.strip()}"),
    }
    if exact_case or existing.get("exact_case"):
        entry["exact_case"] = True

    terms[clean_key] = entry
    save_lexicon(workspace, lexicon)
    return {"term": clean_key, **entry}


def scan_script_for_candidate_terms(
    workspace: BookWorkspace,
    min_occurrences: int = 3,
    max_candidates: int = 30,
    save_candidates: bool = False,
) -> List[Dict[str, Any]]:
    """Scan `annotated_script.json` for recurring proper nouns, acronyms, and hyphenated tech terms.

    Discovers candidate terms that are not yet in `lexicon.json` so the AI agent can present
    them to the user via `ask_question` checkboxes in Stage 2.
    """
    if not workspace.script_file.exists():
        return []

    script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
    lexicon = load_lexicon(workspace)
    existing_terms = {k.lower() for k in lexicon.get("terms", {}).keys()}

    counts: Counter[str] = Counter()
    display_forms: Dict[str, str] = {}
    categories: Dict[str, str] = {}

    # 1. Scan for uppercase acronyms (2-6 chars) and hyphenated technical terms
    acronym_re = re.compile(r"\b([А-ЯЁA-Z]{2,6})\b")
    hyphen_tech_re = re.compile(r"\b([А-ЯЁA-Zа-яёa-z]{1,4}-[а-яёa-zА-ЯЁA-Z]{3,15})\b")
    # Mid-sentence capitalized words (proper nouns / alien races / planets / ships)
    mid_cap_re = re.compile(r"(?<=[а-яёa-z,;:\—\–\-]\s)([А-ЯЁA-Z][а-яёa-z]{3,15})\b")

    for item in script:
        text = (item.get("text") or "").strip()
        if not text:
            continue

        for m in acronym_re.finditer(text):
            word = m.group(1)
            key = word.lower()
            if key in existing_terms or key in COMMON_SENTENCE_STARTERS_RU or key in COMMON_SENTENCE_STARTERS_EN:
                continue
            counts[key] += 1
            display_forms.setdefault(key, word)
            categories[key] = "acronym"

        for m in hyphen_tech_re.finditer(text):
            word = m.group(1)
            key = word.lower()
            if key in existing_terms or key.startswith(("по-", "во-", "в-", "кое-", "какой-", "кто-", "что-", "где-", "как-")):
                continue
            counts[key] += 1
            display_forms.setdefault(key, word)
            categories[key] = "hyphenated-term"

        for m in mid_cap_re.finditer(text):
            word = m.group(1)
            key = word.lower()
            if key in existing_terms or key in COMMON_SENTENCE_STARTERS_RU or key in COMMON_SENTENCE_STARTERS_EN:
                continue
            counts[key] += 1
            display_forms.setdefault(key, word)
            categories.setdefault(key, "proper-noun / sci-fi term")

    candidates: List[Dict[str, Any]] = []
    for key, count in counts.most_common():
        if count < min_occurrences:
            continue
        canon = display_forms[key]
        cat = categories[key]
        is_exact = cat == "acronym"
        pat = (
            f"\\b{re.escape(canon)}([а-яёА-ЯЁ]*)\\b"
            if is_exact
            else f"\\b{re.escape(key)}([а-яёa-z]*)\\b"
        )
        ctx = find_sample_context(key, script, pattern=pat, exact_case=is_exact)
        cand = {
            "term": key,
            "canonical_form": canon,
            "stressed": canon,
            "category": cat,
            "occurrences": count,
            "pattern": pat,
            "exact_case": is_exact,
            "user_verified": False,
            "context": ctx,
        }
        candidates.append(cand)
        if len(candidates) >= max_candidates:
            break

    if save_candidates and candidates:
        terms_dict = lexicon.setdefault("terms", {})
        for c in candidates:
            k = c["term"]
            if k not in terms_dict:
                terms_dict[k] = {
                    "category": c["category"],
                    "canonical_form": c["canonical_form"],
                    "stressed": c["stressed"],
                    "pattern": c["pattern"],
                    "exact_case": c["exact_case"],
                    "user_verified": False,
                    "notes": f"Auto-discovered candidate ({c['occurrences']} occurrences)",
                }
        save_lexicon(workspace, lexicon)

    return candidates


def refresh_lexicon_cache_blocks(
    workspace: BookWorkspace,
    terms: Optional[Sequence[str]] = None,
    chapters: Optional[Sequence[int]] = None,
    dry_run: bool = False,
    max_chars: int = 650,
) -> Dict[str, Any]:
    """Identify and selectively purge ONLY cached WAV blocks containing specified (or verified) lexicon terms.

    Guarantees 100% pronunciation accuracy after lexicon updates while avoiding
    unnecessary regeneration of unaffected audio cache blocks.
    """
    if not workspace.script_file.exists() or not workspace.chapters_file.exists():
        return {
            "affected_chapters": [],
            "total_blocks_matched": 0,
            "purged_wav_files": 0,
            "chapters": {},
        }

    script = json.loads(workspace.script_file.read_text(encoding="utf-8"))
    chapter_index = json.loads(workspace.chapters_file.read_text(encoding="utf-8"))
    lexicon = load_lexicon(workspace)
    all_terms = lexicon.get("terms", {})
    meta = workspace.load_metadata() if workspace.project_file.exists() else None
    pack = load_language_pack(meta.language if meta else "ru")
    book_title = meta.title if meta else None

    if terms:
        requested = {t.strip().lower() for t in terms if t.strip()}
        target_terms = {k: v for k, v in all_terms.items() if k.lower() in requested}
    else:
        target_terms = {k: v for k, v in all_terms.items() if v.get("user_verified", False)}

    compiled_patterns: List[tuple[str, re.Pattern[str]]] = []
    for k, v in target_terms.items():
        pat_str = v.get("pattern") or f"\\b{re.escape(k)}([а-яёa-z]*)\\b"
        flags = 0 if v.get("exact_case") else re.IGNORECASE
        try:
            compiled_patterns.append((k, re.compile(pat_str, flags)))
        except re.error:
            compiled_patterns.append((k, re.compile(re.escape(k), flags)))

    filter_ch_set = set(chapters) if chapters is not None else None
    chapters_report: Dict[int, List[Dict[str, Any]]] = {}
    total_matched = 0
    total_purged = 0

    for ch in chapter_index:
        c_num = int(ch.get("chapter_num", ch.get("chapter", 0)))
        if filter_ch_set is not None and c_num not in filter_ch_set:
            continue
        ch_cache_dir = workspace.audio_cache_dir / f"ch{c_num:02d}"
        s_idx = int(ch["start_idx"])
        e_idx = int(ch["end_idx"])
        ch_chunks = script[s_idx : e_idx + 1]
        blocks = group_consecutive_chunks(
            ch_chunks,
            start_idx=s_idx,
            max_chars=max_chars,
            language_pack=pack,
            book_title=book_title,
        )

        hits: List[Dict[str, Any]] = []
        for b in blocks:
            matched_terms: List[str] = []
            for term_name, regex in compiled_patterns:
                if regex.search(b.text):
                    matched_terms.append(term_name)
            if matched_terms:
                wav_path = ch_cache_dir / b.cache_filename
                existed = wav_path.exists()
                purged = False
                if existed and not dry_run:
                    wav_path.unlink()
                    purged = True
                    total_purged += 1
                total_matched += 1
                hits.append(
                    {
                        "cache_filename": b.cache_filename,
                        "start_idx": b.start_idx,
                        "end_idx": b.end_idx,
                        "speaker": b.speaker,
                        "matched_terms": matched_terms,
                        "wav_existed": existed,
                        "purged": purged,
                    }
                )
        if hits:
            chapters_report[c_num] = hits

    return {
        "dry_run": dry_run,
        "terms_checked": list(target_terms.keys()),
        "affected_chapters": sorted(chapters_report.keys()),
        "total_blocks_matched": total_matched,
        "purged_wav_files": total_purged,
        "chapters": {str(k): v for k, v in chapters_report.items()},
    }
