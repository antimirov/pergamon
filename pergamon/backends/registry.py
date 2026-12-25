"""Auto-registering registries for TTS Synthesis and LLM Annotation Backends."""

from __future__ import annotations

from typing import Dict, Type


class TTSBackendRegistry:
    """Base class for pluggable TTS engines (OpenRouter, ElevenLabs, Colab, Local)."""

    ENGINES: Dict[str, Type["TTSBackendRegistry"]] = {}

    def __init_subclass__(cls, *, name: str, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        if name in TTSBackendRegistry.ENGINES:
            raise ValueError(f"Duplicate TTS backend name: {name}")
        TTSBackendRegistry.ENGINES[name] = cls

    def synthesize(self, text: str, voice_id: str, instruct: str = "") -> bytes:
        """Synthesize a single script block into raw audio bytes."""
        raise NotImplementedError


class LLMBackendRegistry:
    """Base class for pluggable LLM backends (Ask-Gemini subscription, OpenRouter, Local)."""

    BACKENDS: Dict[str, Type["LLMBackendRegistry"]] = {}

    def __init_subclass__(cls, *, name: str, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        if name in LLMBackendRegistry.BACKENDS:
            raise ValueError(f"Duplicate LLM backend name: {name}")
        LLMBackendRegistry.BACKENDS[name] = cls

    def complete(self, prompt: str, system_prompt: str = "") -> str:
        """Run a text completion / structured annotation prompt."""
        raise NotImplementedError
