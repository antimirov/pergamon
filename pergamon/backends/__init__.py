"""Pergamon TTS and LLM backend integrations."""

from pergamon.backends.registry import LLMBackendRegistry, TTSBackendRegistry
from pergamon.backends.openrouter import OpenRouterAudioTTS, get_openrouter_api_key
from pergamon.backends.gemini_direct import (
    GeminiDirectAudioTTS,
    create_prompted_voice,
    create_tts_backend,
    get_gemini_api_key,
    list_gemini_voices,
)

__all__ = [
    "TTSBackendRegistry",
    "LLMBackendRegistry",
    "OpenRouterAudioTTS",
    "get_openrouter_api_key",
    "GeminiDirectAudioTTS",
    "get_gemini_api_key",
    "list_gemini_voices",
    "create_prompted_voice",
    "create_tts_backend",
]
