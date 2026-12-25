"""Unit tests for AI Agent-First Primitives (`status`, `locate`, `repair`, `preview`), Verification Gates, Dual Speakers, and DSP."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from pydub import AudioSegment
from pydub.generators import Sine

from pergamon.backends.openrouter import apply_audio_dsp
from pergamon.cli import main as cli_main
from pergamon.languages.ru import RussianLanguagePack
from pergamon.pipeline.casting import CastRegistry, CharacterEntity, DSPOverride, Modality, RoleTier, VoiceProfile
from pergamon.pipeline.ops import (
    get_pipeline_status,
    locate_audio_timestamp,
    render_scene_preview,
    surgical_repair,
)
from pergamon.pipeline.synthesize import audit_chapter_cache, synthesize_chapter
from pergamon.pipeline.verify import audit_annotated_script
from pergamon.workspace import BookWorkspace, SessionRegistry


def _create_wav(path: Path, duration_sec: float = 1.5, rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    seg = AudioSegment.silent(duration=int(duration_sec * 1000), frame_rate=rate)
    seg.export(str(path), format="wav")


class ProportionalMockTTS:
    """Mock TTS backend generating WAVs proportional to text length."""

    def __init__(self) -> None:
        self.calls = []

    def render_block(self, text: str, voice: VoiceProfile, dsp: Any, out_path: Path) -> bool:
        self.calls.append((text, voice.voice_id, str(out_path)))
        _create_wav(Path(out_path), duration_sec=max(0.8, len(text) / 14.0))
        return True


def test_verify_detects_duplicates_unconfigured_speakers_and_monotonicity(tmp_path: Path):
    pack = RussianLanguagePack()
    cast = CastRegistry()
    cast.add_entity(
        CharacterEntity(
            entity_id="narrator",
            canonical_name="NARRATOR",
            role_tier=RoleTier.NARRATOR,
            voice=VoiceProfile(voice_id="Algieba"),
        )
    )

    script = [
        {"speaker": "NARRATOR", "text": "Крейсер медленно разворачивался к третьей планете системы."},
        {"speaker": "NARRATOR", "text": "Крейсер медленно разворачивался к третьей планете системы."},
        {"speaker": "НЕЗНАКОМЕЦ", "text": "Кто здесь командует этим сектором обороны?"},
    ]
    rep = audit_annotated_script(script, pack, cast_registry=cast)
    assert not rep.is_clean
    assert rep.duplicate_overlaps == [(0, 1)]
    assert rep.unconfigured_speakers == ["НЕЗНАКОМЕЦ"]


def test_dsp_filters_crisp_helmet_telepathy_and_short_utterance_rms():
    # Generate a 600ms quiet sine wave at -32 dBFS
    tone = Sine(1000).to_audio_segment(duration=600, volume=-32.0).set_frame_rate(24000)
    voice = VoiceProfile(voice_id="Orus", pitch_semitones=-0.5, warmth_db=1.5, presence_db=2.0)

    # 1. Crisp helmet radio filter + short-utterance RMS boost
    dsp_helmet = DSPOverride(modality=Modality.RADIO, crisp_helmet=True)
    out_helmet = apply_audio_dsp(tone, voice, dsp_helmet)
    assert len(out_helmet) > 500
    assert out_helmet.dBFS > tone.dBFS  # Boosted toward -20 dBFS target

    # 2. Telepathy shimmer adds +55ms spatial tail
    dsp_telepathy = DSPOverride(modality=Modality.TELEPATHY)
    out_telepathy = apply_audio_dsp(tone, VoiceProfile(voice_id="Aoede"), dsp_telepathy)
    assert len(out_telepathy) >= len(tone) + 50


def test_cps_duration_mismatch_and_dual_speaker_synthesis(tmp_path: Path):
    ws = BookWorkspace.initialize(
        workdir=tmp_path / "ws_dual",
        book_id="test_book",
        title="Тестовая книга",
        author="Автор",
        language="ru",
    )
    chapters = [{"chapter": 1, "chapter_num": 1, "title": "Первая", "slug": "first", "start_idx": 0, "end_idx": 1}]
    script = [
        {"speaker": "NARRATOR", "text": "Наступило утро над космодромом базы Патруля."},
        {"speaker": "ДИК И ЛЕСЛИ", "text": "Мы готовы к вылету, капитан!"},
    ]
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8")
    ws.script_file.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

    cast = CastRegistry()
    cast.add_entity(CharacterEntity(entity_id="narrator", canonical_name="NARRATOR", voice=VoiceProfile(voice_id="Algieba")))
    cast.add_entity(CharacterEntity(entity_id="dik", canonical_name="ДИК", voice=VoiceProfile(voice_id="Puck")))
    cast.add_entity(CharacterEntity(entity_id="lesli", canonical_name="ЛЕСЛИ", voice=VoiceProfile(voice_id="Zubenelgenubi")))
    cast.save(ws.cast_file)

    # Write a truncated 0.1s WAV for a 44-char sentence -> must trigger duration_mismatches in audit_chapter_cache
    ch01_dir = ws.audio_cache_dir / "ch01"
    bad_wav = ch01_dir / "block_00000_00000_NARRATOR.wav"
    _create_wav(bad_wav, duration_sec=0.1)
    audit = audit_chapter_cache(1, script, 0, ch01_dir)
    assert "block_00000_00000_NARRATOR.wav" in audit.duration_mismatches
    assert not audit.is_100_percent_cached_and_valid

    # Synthesizing the chapter automatically replaces the CPS-mismatched WAV and renders the dual speaker block!
    mock_tts = ProportionalMockTTS()
    res = synthesize_chapter(ws, chapter_num=1, tts_backend=mock_tts)
    assert res["total_blocks"] == 2
    assert Path(res["timeline_path"]).exists()

    # Both Puck and Zubenelgenubi were invoked for the dual speaker block 'ДИК И ЛЕСЛИ'
    rendered_voices = [v for _, v, _ in mock_tts.calls]
    assert "Puck" in rendered_voices
    assert "Zubenelgenubi" in rendered_voices


def test_agent_ops_status_locate_repair_and_preview(tmp_path: Path):
    reg_file = tmp_path / "registry.json"
    registry = SessionRegistry(registry_file=reg_file, default_sessions_root=tmp_path / "sessions")
    ws = registry.create_session(
        book_id="ops_test",
        title="Операция Тест",
        author="Дмитрий Воронин",
        language="ru",
        session_id="ops-ru",
    )
    chapters = [
        {"chapter": 1, "chapter_num": 1, "title": "Инструктаж", "slug": "briefing", "start_idx": 0, "end_idx": 2}
    ]
    script = [
        {"speaker": "NARRATOR", "text": "В зале собрались пилоты первой эскадрильи."},
        {"speaker": "СНЕГОВ", "text": "Сегодня мы начинаем учения на орбите."},
        {"speaker": "ДИК", "text": "Есть начать учения немедленно, товарищ капитан!"},
    ]
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8")
    ws.script_file.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

    cast = CastRegistry()
    cast.add_entity(CharacterEntity(entity_id="narrator", canonical_name="NARRATOR", voice=VoiceProfile(voice_id="Algieba")))
    cast.add_entity(CharacterEntity(entity_id="snegov", canonical_name="СНЕГОВ", voice=VoiceProfile(voice_id="Algenib")))
    cast.add_entity(CharacterEntity(entity_id="dik", canonical_name="ДИК", voice=VoiceProfile(voice_id="")))
    cast.save(ws.cast_file)

    # 1. `get_pipeline_status` spots uncast speaker 'ДИК' in chapter 1
    st = get_pipeline_status(ws, chapter_num=1)
    assert st["chapter_detail"]["uncast_speakers"] == ["ДИК"]
    assert "cast audition" in st["recommended_next_command"]

    # 2. Assign voice to ДИК via CLI `pergamon cast assign`
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli_main([
            "--registry-file", str(reg_file),
            "cast", "assign", "-s", "ops-ru",
            "--entity", "dik", "--voice", "Puck", "--pitch", "-0.2", "--json",
        ])
    assert rc == 0

    # 3. Synthesize chapter 1 and test `locate_audio_timestamp`
    mock_tts = ProportionalMockTTS()
    synthesize_chapter(ws, chapter_num=1, tts_backend=mock_tts)

    st_after = get_pipeline_status(ws, chapter_num=1)
    assert st_after["chapter_detail"]["state"] == "MASTERED"

    loc = locate_audio_timestamp(ws, chapter_num=1, timestamp_str="00:08")
    assert loc["chapter_num"] == 1
    assert loc["cache_filename"].endswith(".wav")
    assert "file://" in loc["markdown_link"]

    # 4. Test `render_scene_preview`
    prev = render_scene_preview(ws, chapter_num=1, max_blocks=2, tts_backend=mock_tts)
    assert Path(prev["preview_path"]).exists()
    assert len(prev["speakers"]) >= 2

    # 5. Test `surgical_repair` (reassign chunk #2 speaker from ДИК to СНЕГОВ)
    old_dick_wav = ws.audio_cache_dir / "ch01" / "block_00002_00002_ДИК.wav"
    assert old_dick_wav.exists()
    rep = surgical_repair(ws, action="speaker", chunk_idx=2, new_speaker="СНЕГОВ")
    assert rep["script_length"] == 3
    assert "block_00002_00002_ДИК.wav" in rep["purged_wav_files"]
    assert not old_dick_wav.exists()
    # Chunk #0 (NARRATOR) WAV is completely untouched!
    assert (ws.audio_cache_dir / "ch01" / "block_00000_00000_NARRATOR.wav").exists()
