"""OpenRouter Audio Speech API Backend for Google Gemini Flash TTS."""

from __future__ import annotations

import os
from pathlib import Path
import re
import time
from typing import Dict, List, Optional
from pydub import AudioSegment
import requests

from pergamon.backends.registry import TTSBackendRegistry
from pergamon.pipeline.casting import DSPOverride, Modality, VoiceProfile


def get_openrouter_api_key(workdir: Optional[Path] = None) -> Optional[str]:
    """Retrieve OPENROUTER_API_KEY from environment, session .env, global config, or fallback."""
    key = os.environ.get("OPENROUTER_API_KEY")
    if key:
        return key

    candidates: List[Path] = []
    if workdir:
        candidates.append(Path(workdir) / ".env")
    candidates.append(Path(os.environ.get("PERGAMON_CONFIG_DIR", Path.home() / ".config" / "pergamon")) / ".env")

    for p in candidates:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("OPENROUTER_API_KEY="):
                    val = line.split("=", 1)[1].strip()
                    if val:
                        os.environ["OPENROUTER_API_KEY"] = val
                        return val
    return None


def apply_audio_dsp(
    seg: AudioSegment,
    voice: VoiceProfile,
    dsp: DSPOverride,
) -> AudioSegment:
    """Apply pitch shift, radio/intercom/helmet/telepathy filtering, speedup, warmth, presence, and short-utterance RMS normalization."""
    # 1. Pitch shift
    if voice.pitch_semitones != 0.0:
        new_rate = int(seg.frame_rate * (2.0 ** (voice.pitch_semitones / 12.0)))
        seg = seg._spawn(seg.raw_data, overrides={"frame_rate": new_rate}).set_frame_rate(seg.frame_rate)

    # 2. Modality filtering
    if dsp.modality == Modality.RADIO:
        if getattr(dsp, "crisp_helmet", False):
            # Steep 24dB/oct two-pass tactical helmet comms filter (480-2500Hz) + mid presence boost
            hp = dsp.highpass_hz or 480
            lp = dsp.lowpass_hz or 2500
            band = seg.high_pass_filter(hp).high_pass_filter(hp).low_pass_filter(lp).low_pass_filter(lp)
            mid_presence = band.high_pass_filter(1200).low_pass_filter(2200).apply_gain(5.0)
            gain = dsp.gain_db if dsp.gain_db != 2.5 else 4.0
            seg = band.overlay(mid_presence) + gain
        else:
            hp = dsp.highpass_hz or 350
            lp = dsp.lowpass_hz or 3200
            seg = seg.high_pass_filter(hp).low_pass_filter(lp) + dsp.gain_db
    elif dsp.modality == Modality.INTERCOM:
        hp = dsp.highpass_hz or 300
        lp = dsp.lowpass_hz or 3600
        seg = seg.high_pass_filter(hp).low_pass_filter(lp) + dsp.gain_db
    elif dsp.modality == Modality.TELEPATHY:
        # Ethereal spatial double-voice resonance (+55ms shimmer at -11dB)
        shimmer = AudioSegment.silent(duration=55, frame_rate=seg.frame_rate) + (seg.high_pass_filter(600) - 11.0)
        padded = seg + AudioSegment.silent(duration=55, frame_rate=seg.frame_rate)
        seg = padded.overlay(shimmer) + dsp.gain_db
    elif dsp.modality == Modality.WHISPER:
        seg = seg.high_pass_filter(250) + (dsp.gain_db if dsp.gain_db != 0.0 else -1.5)
    elif dsp.modality == Modality.MEGAPHONE:
        hp = dsp.highpass_hz or 550
        lp = dsp.lowpass_hz or 2800
        seg = seg.high_pass_filter(hp).high_pass_filter(hp).low_pass_filter(lp).low_pass_filter(lp) + (
            dsp.gain_db if dsp.gain_db != 0.0 else 3.5
        )

    # 3. Speed adjustment
    if voice.speed != 1.0 and 0.5 <= voice.speed <= 2.0:
        if voice.speed > 1.0 and len(seg) >= 350:
            seg = seg.speedup(playback_speed=voice.speed)
        else:
            slow_rate = int(seg.frame_rate * voice.speed)
            seg = seg._spawn(seg.raw_data, overrides={"frame_rate": slow_rate}).set_frame_rate(seg.frame_rate)

    # 4. Analog broadcast mic warmth (<350Hz) and vocal presence (900-2800Hz)
    if voice.warmth_db > 0.0:
        low_band = seg.low_pass_filter(350).apply_gain(voice.warmth_db)
        high_band = seg.high_pass_filter(350)
        seg = low_band.overlay(high_band)

    if getattr(voice, "presence_db", 0.0) != 0.0:
        presence_band = seg.high_pass_filter(900).low_pass_filter(2800).apply_gain(voice.presence_db)
        seg = seg.overlay(presence_band)

    # 5. Short-utterance RMS normalization (prevents volume dips on short interjections <= 2.0s)
    dur_sec = len(seg) / 1000.0
    if 0.05 < dur_sec <= 2.0 and seg.dBFS > -50.0:
        target_dbfs = -20.0
        gain_needed = target_dbfs - seg.dBFS
        gain_needed = max(-6.0, min(9.0, gain_needed))
        if abs(gain_needed) > 0.5:
            seg = seg.apply_gain(gain_needed)
            if seg.max_dBFS > -1.0:
                seg = seg.apply_gain(-1.0 - seg.max_dBFS)

    return seg


class OpenRouterAudioTTS(TTSBackendRegistry, name="openrouter_audio"):
    """Enterprise unthrottled Google Flash 3.8 TTS via OpenRouter."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "google/gemini-3.8-flash-tts",
        workdir: Optional[Path] = None,
    ) -> None:
        self.workdir = workdir
        self.api_key = api_key or get_openrouter_api_key(workdir=workdir)
        self.model = model

    def render_block(
        self,
        text: str,
        voice: VoiceProfile,
        dsp: DSPOverride,
        out_path: Path,
        max_attempts: int = 4,
        instruct: str = "",
    ) -> bool:
        """Render a single block text into an inode-isolated WAV file with DSP filters applied."""
        if not self.api_key:
            self.api_key = get_openrouter_api_key()
            if not self.api_key:
                raise ValueError("OPENROUTER_API_KEY is not set or found in configuration.")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        voice_name = voice.voice_id or "Algieba"
        payload = {
            "model": self.model,
            "input": text,
            "voice": voice_name,
        }

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        for attempt in range(max_attempts):
            try:
                resp = requests.post(
                    "https://openrouter.ai/api/v1/audio/speech",
                    headers=headers,
                    json=payload,
                    timeout=60,
                )
                if resp.status_code == 200 and len(resp.content) > 100:
                    seg = AudioSegment(data=resp.content, sample_width=2, frame_rate=24000, channels=1)
                    processed = apply_audio_dsp(seg, voice, dsp)
                    processed.export(out_path, format="wav")
                    return True
                elif resp.status_code == 429:
                    wait_t = 5.0 * (2 ** attempt)
                    time.sleep(wait_t)
                elif resp.status_code == 502 and "empty audio stream" in resp.text:
                    sub_segs = self._split_and_render_subsentences(text, voice_name, headers)
                    if sub_segs:
                        combined = AudioSegment.empty()
                        for i_s, sseg in enumerate(sub_segs):
                            if i_s > 0:
                                combined += AudioSegment.silent(duration=180)
                            combined += sseg
                        processed = apply_audio_dsp(combined, voice, dsp)
                        processed.export(out_path, format="wav")
                        return True
                else:
                    time.sleep(2.0)
            except Exception:
                time.sleep(3.0)

        return False

    def _split_and_render_subsentences(
        self, text: str, voice_name: str, headers: Dict[str, str]
    ) -> Optional[List[AudioSegment]]:
        sent_pattern = re.compile(r'([^\s].*?[.!?…:]+[\"»\'\”]?)(?=\s+[А-ЯA-Z«\"\'\—\–\-]|\s*$)')
        raw_sentences = [m.strip() for m in sent_pattern.findall(text) if m.strip()]
        if not raw_sentences:
            raw_sentences = [text.strip()]

        pieces: List[str] = []
        for s in raw_sentences:
            if len(s) <= 220:
                pieces.append(s)
            else:
                clauses = [
                    c.strip()
                    for c in re.split(
                        r'(?<=[;:\—\-\(\)])\s+|(?<=,)\s+(?=(?:а|но|что|чтобы|когда|который|которая|которые|если|где|куда|откуда|хотя|причем|поскольку|от|до|в|на|с|по)\b)',
                        s,
                        flags=re.IGNORECASE,
                    )
                    if c.strip()
                ]
                if not clauses:
                    clauses = [c.strip() for c in re.split(r'(?<=[,;:\—\-\(\)])\s+', s) if c.strip()]
                cur = ""
                for c in clauses:
                    if not cur:
                        cur = c
                    elif len(cur) + 1 + len(c) <= 220:
                        cur += " " + c
                    else:
                        pieces.append(cur)
                        cur = c
                if cur:
                    pieces.append(cur)

        if len(pieces) <= 1:
            return None

        sub_segs: List[AudioSegment] = []
        for s_text in pieces:
            s_payload = {"model": self.model, "input": s_text, "voice": voice_name}
            s_resp = requests.post(
                "https://openrouter.ai/api/v1/audio/speech",
                headers=headers,
                json=s_payload,
                timeout=60,
            )
            if s_resp.status_code == 200 and len(s_resp.content) > 100:
                sub_segs.append(AudioSegment(data=s_resp.content, sample_width=2, frame_rate=24000, channels=1))
                time.sleep(0.2)
            else:
                return None
        return sub_segs
