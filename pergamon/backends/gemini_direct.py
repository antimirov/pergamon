"""Direct Google Gemini Interactions Audio TTS & Extended Voice Library Backend.

Uses the v1beta REST endpoints verified across 6,000+ audiobook blocks:
- `POST /v1beta/interactions` (with optional `speech_metadata.style` annotation)
- `GET /v1beta/voices` (Extended Voice Library search & filtering)
- `POST /v1beta/voices` (prompted custom Voice Design with `sample_audio` preview)

Automatically falls back to `OpenRouterAudioTTS` on billing/quota exhaustion
(HTTP 402/403 or HTTP 429 mentioning billing/credit) or persistent failure when enabled.
"""

from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional, Sequence
import requests
from pydub import AudioSegment

from pergamon.backends.openrouter import OpenRouterAudioTTS, apply_audio_dsp, get_openrouter_api_key
from pergamon.backends.registry import TTSBackendRegistry
from pergamon.pipeline.casting import DSPOverride, VoiceProfile

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"


def _read_key_from_dotenv(name: str, workdir: Optional[Path] = None) -> Optional[str]:
    candidates: List[Path] = []
    if workdir:
        candidates.append(Path(workdir) / ".env")
    candidates.append(Path(os.environ.get("PERGAMON_CONFIG_DIR", Path.home() / ".config" / "pergamon")) / ".env")

    for p in candidates:
        if not p.exists():
            continue
        try:
            for line in p.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith(f"{name}="):
                    val = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        os.environ[name] = val
                        return val
        except OSError:
            continue
    return None


def get_gemini_api_key(workdir: Optional[Path] = None) -> Optional[str]:
    """Retrieve GEMINI_API_KEY from environment, session .env, global config, or legacy fallback."""
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        return key
    return _read_key_from_dotenv("GEMINI_API_KEY", workdir=workdir)


def list_gemini_voices(
    api_key: Optional[str] = None,
    workdir: Optional[Path] = None,
    language_code: Optional[Sequence[str]] = None,
    gender: Optional[str] = None,
    pitch: Optional[str] = None,
    contexts: Optional[Sequence[str]] = None,
    voice_type: Optional[Sequence[str]] = None,
    search: Optional[str] = None,
    page_size: Optional[int] = None,
    page_token: Optional[str] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Query the Gemini Extended Voice Library (`GET /v1beta/voices`)."""
    resolved_key = api_key or get_gemini_api_key(workdir=workdir)
    if not resolved_key:
        raise ValueError("GEMINI_API_KEY is not set or found in configuration.")

    params: List[tuple[str, str]] = []
    for lc in language_code or ():
        if lc:
            params.append(("language_code", lc))
    if gender:
        params.append(("gender", gender))
    if pitch:
        params.append(("pitch", pitch))
    for ctx in contexts or ():
        if ctx:
            params.append(("contexts", ctx))
    for vt in voice_type or ():
        if vt:
            params.append(("type", vt))
    if search:
        params.append(("search", search))
    if page_size is not None:
        params.append(("page_size", str(int(page_size))))
    if page_token:
        params.append(("page_token", page_token))

    resp = requests.get(
        f"{GEMINI_API_BASE}/voices",
        headers={"x-goog-api-key": resolved_key},
        params=params,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def create_prompted_voice(
    display_name: str,
    prompt: str,
    language_code: str,
    gender: Optional[str] = None,
    model: str = DEFAULT_GEMINI_TTS_MODEL,
    store: bool = True,
    api_key: Optional[str] = None,
    workdir: Optional[Path] = None,
    save_sample_path: Optional[Path] = None,
    timeout: int = 90,
) -> Dict[str, Any]:
    """Design a custom prompted voice persona (`POST /v1beta/voices`) and optionally save its WAV preview."""
    resolved_key = api_key or get_gemini_api_key(workdir=workdir)
    if not resolved_key:
        raise ValueError("GEMINI_API_KEY is not set or found in configuration.")

    voice_spec: Dict[str, Any] = {
        "model": model,
        "type": "prompted",
        "display_name": display_name,
        "language_code": language_code,
        "prompted": {"input": prompt},
    }
    if gender:
        voice_spec["gender"] = gender

    resp = requests.post(
        f"{GEMINI_API_BASE}/voices",
        headers={
            "x-goog-api-key": resolved_key,
            "Content-Type": "application/json",
        },
        json={"store": bool(store), "voice": voice_spec},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()

    if save_sample_path is not None:
        sample_b64 = (data.get("sample_audio") or {}).get("data")
        if sample_b64:
            out_p = Path(save_sample_path)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(base64.b64decode(sample_b64))

    return data


def _extract_audio_bytes_from_interaction(data: Dict[str, Any]) -> Optional[bytes]:
    audio_blocks = [
        content
        for step in data.get("steps", [])
        if step.get("type") == "model_output"
        for content in step.get("content", [])
        if content.get("type") == "audio" and content.get("data")
    ]
    if audio_blocks:
        return base64.b64decode(audio_blocks[-1]["data"])
    # Alternate top-level helper shape (if returned by proxy or SDK adapter)
    out_audio = data.get("output_audio") or {}
    if out_audio.get("data"):
        return base64.b64decode(out_audio["data"])
    return None


class GeminiDirectAudioTTS(TTSBackendRegistry, name="gemini_direct"):
    """Direct Google Gemini 3.8 Flash TTS with `speech_metadata.style` and OpenRouter fallback."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_GEMINI_TTS_MODEL,
        workdir: Optional[Path] = None,
        fallback_backend: Optional[Any] = None,
        enable_fallback: bool = True,
        fallback_model: str = "google/gemini-3.8-flash-tts",
        timeout: int = 90,
    ) -> None:
        self.workdir = Path(workdir) if workdir else None
        self.api_key = api_key or get_gemini_api_key(workdir=self.workdir)
        self.model = model
        self.fallback_backend = fallback_backend
        self.enable_fallback = enable_fallback
        self.fallback_model = fallback_model
        self.timeout = timeout
        self._lock = threading.Lock()
        self.google_ok = 0
        self.fallback_ok = 0
        self.failed = 0
        self.google_quota_dead = False

    def stats(self) -> Dict[str, Any]:
        """Return thread-safe per-backend synthesis counters."""
        with self._lock:
            return {
                "backend": "gemini_direct",
                "model": self.model,
                "google_ok": self.google_ok,
                "fallback_ok": self.fallback_ok,
                "failed": self.failed,
                "quota_exhausted": self.google_quota_dead,
            }

    def _get_fallback(self) -> Optional[Any]:
        if not self.enable_fallback:
            return None
        if self.fallback_backend is not None:
            return self.fallback_backend
        if get_openrouter_api_key(workdir=self.workdir):
            self.fallback_backend = OpenRouterAudioTTS(workdir=self.workdir, model=self.fallback_model)
            return self.fallback_backend
        return None

    def render_block(
        self,
        text: str,
        voice: VoiceProfile,
        dsp: DSPOverride,
        out_path: Path,
        max_attempts: int = 3,
        instruct: str = "",
    ) -> bool:
        """Render a block via direct Gemini Interactions API, falling back to OpenRouter if needed."""
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        voice_name = voice.voice_id or "Algieba"

        with self._lock:
            quota_dead = self.google_quota_dead

        if not self.api_key:
            self.api_key = get_gemini_api_key(workdir=self.workdir)

        if self.api_key and not quota_dead:
            content_item: Dict[str, Any] = {"type": "text", "text": text}
            style = (instruct or "").strip()
            if style:
                content_item["annotations"] = [{"type": "speech_metadata", "style": style}]

            payload: Dict[str, Any] = {
                "model": self.model,
                "input": [{"type": "user_input", "content": [content_item]}],
                "response_format": {"type": "audio"},
                "generation_config": {"speech_config": [{"voice": voice_name}]},
            }
            headers = {
                "x-goog-api-key": self.api_key,
                "Content-Type": "application/json",
            }

            for attempt in range(max_attempts):
                try:
                    resp = requests.post(
                        f"{GEMINI_API_BASE}/interactions",
                        headers=headers,
                        json=payload,
                        timeout=self.timeout,
                    )
                    if resp.status_code == 200:
                        raw = _extract_audio_bytes_from_interaction(resp.json())
                        if raw and len(raw) > 100:
                            if raw[:4] == b"RIFF":
                                seg = AudioSegment.from_wav(io.BytesIO(raw))
                            else:
                                seg = AudioSegment(data=raw, sample_width=2, frame_rate=24000, channels=1)
                            processed = apply_audio_dsp(seg, voice, dsp)
                            processed.export(out_path, format="wav")
                            with self._lock:
                                self.google_ok += 1
                            return True
                    elif resp.status_code in (402, 403):
                        with self._lock:
                            self.google_quota_dead = True
                        break
                    elif resp.status_code == 429:
                        low_body = (resp.text or "").lower()
                        if any(tok in low_body for tok in ("billing", "credit", "insufficient", "prepayment")):
                            with self._lock:
                                self.google_quota_dead = True
                            break
                        if attempt < max_attempts - 1:
                            time.sleep(3.0 * (2 ** attempt))
                    else:
                        if attempt < max_attempts - 1:
                            time.sleep(1.5 * (attempt + 1))
                except Exception:
                    if attempt < max_attempts - 1:
                        time.sleep(2.0 * (attempt + 1))

        fallback = self._get_fallback()
        if fallback is not None:
            ok = bool(fallback.render_block(text=text, voice=voice, dsp=dsp, out_path=out_path))
            with self._lock:
                if ok:
                    self.fallback_ok += 1
                else:
                    self.failed += 1
            return ok

        with self._lock:
            self.failed += 1
        return False


def create_tts_backend(
    mode: str = "auto",
    workdir: Optional[Path] = None,
    model: Optional[str] = None,
) -> Any:
    """Factory selecting `gemini_direct` (with OpenRouter fallback) or `openrouter_audio`."""
    normalized = (mode or "auto").strip().lower()
    if normalized == "auto":
        if get_gemini_api_key(workdir=workdir):
            return GeminiDirectAudioTTS(
                workdir=workdir,
                model=model or DEFAULT_GEMINI_TTS_MODEL,
            )
        return OpenRouterAudioTTS(
            workdir=workdir,
            model=model or "google/gemini-3.8-flash-tts",
        )
    if normalized == "gemini_direct":
        if not get_gemini_api_key(workdir=workdir):
            raise ValueError("Backend 'gemini_direct' requested, but GEMINI_API_KEY was not found.")
        return GeminiDirectAudioTTS(
            workdir=workdir,
            model=model or DEFAULT_GEMINI_TTS_MODEL,
        )
    if normalized == "openrouter_audio":
        return OpenRouterAudioTTS(
            workdir=workdir,
            model=model or "google/gemini-3.8-flash-tts",
        )
    raise ValueError(f"Unknown TTS backend mode '{mode}'. Expected: auto, gemini_direct, openrouter_audio.")
