"""Unit tests for direct Google Gemini Interactions TTS backend & Extended Voice Library."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from pydub import AudioSegment

from pergamon.backends.gemini_direct import (
    GeminiDirectAudioTTS,
    create_prompted_voice,
    create_tts_backend,
    list_gemini_voices,
)
from pergamon.backends.openrouter import OpenRouterAudioTTS
from pergamon.pipeline.casting import DSPOverride, Modality, VoiceProfile


def _wav_bytes(duration_ms: int = 300) -> bytes:
    buf = io.BytesIO()
    AudioSegment.silent(duration=duration_ms, frame_rate=24000).export(buf, format="wav")
    return buf.getvalue()


def _pcm_bytes(duration_ms: int = 300) -> bytes:
    return AudioSegment.silent(duration=duration_ms, frame_rate=24000).set_channels(1).set_sample_width(2).raw_data


def _mock_resp(status_code: int, json_data: Any = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.json.return_value = json_data if json_data is not None else {}
    resp.raise_for_status.return_value = None
    return resp


def test_gemini_direct_wav_and_speech_metadata_style(tmp_path: Path):
    out_wav = tmp_path / "line1.wav"
    audio_b64 = base64.b64encode(_wav_bytes(400)).decode("ascii")
    payload_resp = {
        "steps": [
            {
                "type": "model_output",
                "content": [{"type": "audio", "data": audio_b64}],
            }
        ]
    }
    backend = GeminiDirectAudioTTS(api_key="test-key", enable_fallback=False)
    with patch("pergamon.backends.gemini_direct.requests.post", return_value=_mock_resp(200, payload_resp)) as mock_post:
        ok = backend.render_block(
            text="Пора выдвигаться!",
            voice=VoiceProfile(voice_id="Enzo"),
            dsp=DSPOverride(modality=Modality.NORMAL),
            out_path=out_wav,
            instruct="tense and resolute",
        )
    assert ok is True
    assert out_wav.exists()
    assert backend.stats()["google_ok"] == 1
    sent_json = mock_post.call_args.kwargs["json"]
    content_item = sent_json["input"][0]["content"][0]
    assert content_item["annotations"] == [{"type": "speech_metadata", "style": "tense and resolute"}]
    assert sent_json["generation_config"]["speech_config"] == [{"voice": "Enzo"}]


def test_gemini_direct_raw_pcm_without_instruct(tmp_path: Path):
    out_wav = tmp_path / "pcm.wav"
    pcm_b64 = base64.b64encode(_pcm_bytes(300)).decode("ascii")
    payload_resp = {
        "steps": [{"type": "model_output", "content": [{"type": "audio", "data": pcm_b64}]}]
    }
    backend = GeminiDirectAudioTTS(api_key="test-key", enable_fallback=False)
    with patch("pergamon.backends.gemini_direct.requests.post", return_value=_mock_resp(200, payload_resp)) as mock_post:
        ok = backend.render_block(
            text="Тихо.",
            voice=VoiceProfile(voice_id="Algieba"),
            dsp=DSPOverride(modality=Modality.NORMAL),
            out_path=out_wav,
        )
    assert ok is True
    assert out_wav.exists()
    content_item = mock_post.call_args.kwargs["json"]["input"][0]["content"][0]
    assert "annotations" not in content_item


def test_gemini_direct_billing_fallback_to_openrouter(tmp_path: Path):
    out_wav = tmp_path / "fb.wav"
    fake_fb = MagicMock()

    def _fb_render(text, voice, dsp, out_path):
        Path(out_path).write_bytes(_wav_bytes(250))
        return True

    fake_fb.render_block.side_effect = _fb_render
    backend = GeminiDirectAudioTTS(api_key="test-key", fallback_backend=fake_fb)

    with patch(
        "pergamon.backends.gemini_direct.requests.post",
        return_value=_mock_resp(429, text="Billing account credit exhausted"),
    ):
        ok = backend.render_block(
            text="Проверка резерва.",
            voice=VoiceProfile(voice_id="Orus"),
            dsp=DSPOverride(modality=Modality.NORMAL),
            out_path=out_wav,
        )
    assert ok is True
    st = backend.stats()
    assert st["quota_exhausted"] is True
    assert st["fallback_ok"] == 1
    assert st["google_ok"] == 0
    assert fake_fb.render_block.call_count == 1


def test_gemini_direct_transient_429_retries_without_killing_quota(tmp_path: Path):
    out_wav = tmp_path / "retry.wav"
    audio_b64 = base64.b64encode(_wav_bytes(300)).decode("ascii")
    ok_resp = _mock_resp(200, {"steps": [{"type": "model_output", "content": [{"type": "audio", "data": audio_b64}]}]})
    rate_resp = _mock_resp(429, text="Quota exceeded for quota metric Requests per minute")

    backend = GeminiDirectAudioTTS(api_key="test-key", enable_fallback=False)
    with (
        patch("pergamon.backends.gemini_direct.requests.post", side_effect=[rate_resp, ok_resp]),
        patch("pergamon.backends.gemini_direct.time.sleep"),
    ):
        ok = backend.render_block(
            text="Повторная попытка.",
            voice=VoiceProfile(voice_id="Algieba"),
            dsp=DSPOverride(modality=Modality.NORMAL),
            out_path=out_wav,
        )
    assert ok is True
    assert backend.stats()["quota_exhausted"] is False
    assert backend.stats()["google_ok"] == 1


def test_create_tts_backend_auto_selection(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    b1 = create_tts_backend("auto")
    assert isinstance(b1, GeminiDirectAudioTTS)

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with patch("pergamon.backends.gemini_direct.get_gemini_api_key", return_value=None):
        b2 = create_tts_backend("auto")
    assert isinstance(b2, OpenRouterAudioTTS)


def test_list_and_create_prompted_voice(tmp_path: Path):
    with patch(
        "pergamon.backends.gemini_direct.requests.get",
        return_value=_mock_resp(200, {"voices": [{"id": "voice_1", "display_name": "Capt", "type": "prebuilt"}]}),
    ) as mock_get:
        data = list_gemini_voices(
            api_key="k",
            language_code=["ru-RU", "en-US"],
            gender="male",
            voice_type=["prebuilt"],
            search="deep",
        )
    assert len(data["voices"]) == 1
    assert ("language_code", "ru-RU") in mock_get.call_args.kwargs["params"]
    assert ("search", "deep") in mock_get.call_args.kwargs["params"]

    sample_out = tmp_path / "sample.wav"
    sample_b64 = base64.b64encode(_wav_bytes(200)).decode("ascii")
    with patch(
        "pergamon.backends.gemini_direct.requests.post",
        return_value=_mock_resp(200, {"id": "voice_custom_1", "sample_audio": {"data": sample_b64}}),
    ):
        created = create_prompted_voice(
            display_name="Old Admiral",
            prompt="Gravelly Russian admiral in his late 60s.",
            language_code="ru-RU",
            gender="male",
            api_key="k",
            save_sample_path=sample_out,
        )
    assert created["id"] == "voice_custom_1"
    assert sample_out.exists()
    assert sample_out.stat().st_size > 100
