"""Unit tests for Stage 5: Audio Cache Auditing, Block Grouping, and Chapter Synthesis."""

from typing import Any
from pathlib import Path
import json
from pydub import AudioSegment

from pergamon.pipeline.casting import CastRegistry, CharacterEntity, RoleTier, VoiceProfile
from pergamon.pipeline.synthesize import (
    AudioBlockSpec,
    assemble_chapter_audio,
    group_consecutive_chunks,
    synthesize_chapter,
    CHAPTER_PRE_PAUSE_MS,
    CHAPTER_POST_PAUSE_MS,
)
from pergamon.workspace import BookWorkspace, WorkspaceMetadata


def _create_dummy_wav(path: Path, duration_sec: float = 0.5, rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    seg = AudioSegment.silent(duration=int(duration_sec * 1000), frame_rate=rate)
    seg.export(str(path), format="wav")


class MockTTSBackend:
    """Mock TTS backend that writes deterministic valid WAV audio files."""

    def __init__(self) -> None:
        self.calls = []

    def render_block(self, text: str, voice: VoiceProfile, dsp: Any, out_path: Path) -> bool:
        self.calls.append((text, voice.voice_id, str(out_path)))
        _create_dummy_wav(Path(out_path), duration_sec=max(0.5, len(text) / 14.0))
        return True


def test_group_consecutive_chunks_merging_and_breaks():
    chunks = [
        {"speaker": "NARRATOR", "text": "Первое предложение."},
        {"speaker": "NARRATOR", "text": "Второе предложение."},
        {"speaker": "СЕРГЕЕВ", "text": "Приветствую, капитан!"},
        {"speaker": "СЕРГЕЕВ", "text": "Как обстановка?"},
        {"speaker": "NARRATOR", "text": "[Документ: Запись перехвата]"},
        {"speaker": "NARRATOR", "text": "Прошел час."},
    ]
    groups = group_consecutive_chunks(chunks, start_idx=10, max_chars=650)
    assert len(groups) == 3
    # First group merges 2 narrator chunks
    assert groups[0].start_idx == 10
    assert groups[0].end_idx == 11
    assert groups[0].speaker == "NARRATOR"
    assert groups[0].cache_filename == "block_00010_00011_NARRATOR.wav"

    # Second group merges Sergeev
    assert groups[1].start_idx == 12
    assert groups[1].end_idx == 13
    assert groups[1].speaker == "СЕРГЕЕВ"
    assert groups[1].cache_filename == "block_00012_00013_СЕРГЕЕВ.wav"

    # Document header + following narrator text merge within max_chars
    assert groups[2].start_idx == 14
    assert groups[2].end_idx == 15
    assert groups[2].speaker == "NARRATOR"


def test_assemble_chapter_audio_with_heading(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    heading_wav = cache_dir / "heading_ch01.wav"
    block_wav1 = cache_dir / "block_00001_00001_NARRATOR.wav"
    block_wav2 = cache_dir / "block_00002_00002_СЕРГЕЕВ.wav"

    _create_dummy_wav(heading_wav, duration_sec=0.2)
    _create_dummy_wav(block_wav1, duration_sec=0.3)
    _create_dummy_wav(block_wav2, duration_sec=0.3)

    blocks = [
        AudioBlockSpec(start_idx=1, end_idx=1, speaker="NARRATOR", text="Начало главы.", instruct="", cache_filename=block_wav1.name),
        AudioBlockSpec(start_idx=2, end_idx=2, speaker="СЕРГЕЕВ", text="Так точно.", instruct="", cache_filename=block_wav2.name),
    ]

    audio = assemble_chapter_audio(blocks, cache_dir=cache_dir, chapter_num=1, heading_wav=heading_wav)
    assert len(audio) > 1000  # Pacing pauses + heading + blocks
    # Contains pre-heading and post-heading pauses
    assert len(audio) >= (CHAPTER_PRE_PAUSE_MS + CHAPTER_POST_PAUSE_MS)


def test_synthesize_chapter_with_mock_backend(tmp_path: Path):
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    ws = BookWorkspace(ws_dir)

    # Setup project.json
    meta = WorkspaceMetadata(
        session_id="test-session",
        book_id="operation_solitude",
        title="Операция «Одиночество»",
        author="Дмитрий Воронин",
        language="ru",
        source_ebook="",
        created_at="2026-10-14T00:00:00Z",
        audio_dir=str(ws_dir),
        current_stage="cast",
        total_chapters=1,
    )
    ws.save_metadata(meta)

    # Setup chapter_index.json
    chapters = [
        {
            "chapter": 1,
            "title": "Претендент",
            "start_idx": 0,
            "end_idx": 1,
        }
    ]
    ws.chapters_file.write_text(json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8")

    # Setup annotated_script.json
    script = [
        {"speaker": "NARRATOR", "text": "Солнце медленно опускалось за горизонт."},
        {"speaker": "СЕРГЕЕВ", "text": "Капитан, наш тАкр готов к старту."},
    ]
    ws.script_file.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

    # Setup cast.json
    cast = CastRegistry()
    cast.add_entity(
        CharacterEntity(
            entity_id="narrator",
            canonical_name="NARRATOR",
            role_tier=RoleTier.NARRATOR,
            voice=VoiceProfile(voice_id="Algieba", warmth_db=2.5),
        )
    )
    cast.add_entity(
        CharacterEntity(
            entity_id="sergeev",
            canonical_name="Сергеев",
            role_tier=RoleTier.MAJOR,
            voice=VoiceProfile(voice_id="Orus", pitch_semitones=-0.5),
        )
    )
    cast.save(ws.cast_file)

    # Setup cover.png
    _create_dummy_wav(ws.workdir / "cover.png", duration_sec=0.01)

    mock_backend = MockTTSBackend()
    res = synthesize_chapter(
        workspace=ws,
        chapter_num=1,
        concurrency=2,
        tts_backend=mock_backend,
    )

    assert res["chapter_num"] == 1
    assert res["total_blocks"] == 2
    assert res["newly_rendered"] == 2
    assert Path(res["audio_output_path"]).exists()
    assert Path(res["final_book_path"]).exists()
    assert res["tags"]["artist"] == "Дмитрий Воронин"
    assert res["tags"]["album"] == "Операция «Одиночество»"
    assert "Глава первая." in res["tags"]["title"]

    # Verify heading was also rendered
    heading_path = ws.audio_cache_dir / "ch01" / "heading_ch01.wav"
    assert heading_path.exists()

    # Re-running with assemble_only succeeds with zero newly rendered
    res_assemble = synthesize_chapter(
        workspace=ws,
        chapter_num=1,
        concurrency=2,
        assemble_only=True,
        tts_backend=mock_backend,
    )
    assert res_assemble["newly_rendered"] == 0
