"""Unit tests for Stage 4 Entity-Persona Casting, Identity Merging, and Radio Callsigns."""

import unittest

from pergamon.pipeline.casting import (
    CastRegistry,
    CharacterEntity,
    Modality,
    RoleTier,
    VoiceProfile,
)


class TestCastingEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = CastRegistry()

        # 1. Canonical character: Bob Johnson
        self.registry.add_entity(
            CharacterEntity(
                entity_id="bob_johnson",
                canonical_name="Боб Джонсон",
                gender="male",
                role_tier=RoleTier.MAJOR,
                voice=VoiceProfile(
                    voice_id="Algenib",
                    pitch_semitones=-0.5,
                    default_instruct="Calm, seasoned military pilot.",
                ),
                line_count=120,
                chapters_present=[2, 3, 5, 8],
                sample_quotes=["Держи строй, кадет."],
            )
        )

        # 2. Initially discovered separate speakers from raw annotation pass:
        #    - "НЕЗНАКОМЕЦ" (Stranger in Chapter 2, later revealed as Bob)
        #    - "ОРЕЛ" (Eagle — Bob's fighter radio callsign in Chapter 5)
        self.registry.add_entity(
            CharacterEntity(
                entity_id="stranger_ch2",
                canonical_name="Незнакомец",
                gender="male",
                role_tier=RoleTier.MINOR,
                line_count=15,
                chapters_present=[2],
                sample_quotes=["Садись, подвезу до базы."],
            )
        )
        self.registry.add_entity(
            CharacterEntity(
                entity_id="callsign_eagle",
                canonical_name="Орел",
                gender="male",
                role_tier=RoleTier.SUPPORTING,
                line_count=35,
                chapters_present=[5, 8],
                sample_quotes=["Орел — базе, захожу на цель!"],
            )
        )

    def test_merge_stranger_and_radio_callsign_into_bob(self) -> None:
        # Merge "Незнакомец" -> Bob (normal voice)
        self.registry.merge_entities(
            source_entity_id="stranger_ch2",
            target_entity_id="bob_johnson",
            modality=Modality.NORMAL,
            notes="Revealed as Bob at end of Ch 2",
        )
        # Merge "Орел" -> Bob (with RADIO DSP effect!)
        self.registry.merge_entities(
            source_entity_id="callsign_eagle",
            target_entity_id="bob_johnson",
            modality=Modality.RADIO,
            notes="Bob's fighter cockpit callsign",
        )

        # Only 1 canonical entity remains, with combined line counts
        self.assertEqual(len(self.registry.entities), 1)
        self.assertEqual(self.registry.entities["bob_johnson"].line_count, 170)

        # Resolving "НЕЗНАКОМЕЦ" uses Bob's voice without radio filter
        stranger_call = self.registry.resolve("Незнакомец", chapter_num=2)
        self.assertEqual(stranger_call.entity_id, "bob_johnson")
        self.assertEqual(stranger_call.voice.voice_id, "Algenib")
        self.assertEqual(stranger_call.dsp.modality, Modality.NORMAL)
        self.assertIsNone(stranger_call.dsp.highpass_hz)

        # Resolving "ОРЕЛ" uses the EXACT SAME voice actor ("Algenib", -0.5st)
        # PLUS automatic tactical radio bandpass filter (350Hz - 3200Hz, +2.0dB)
        eagle_call = self.registry.resolve("Орел", chapter_num=5)
        self.assertEqual(eagle_call.entity_id, "bob_johnson")
        self.assertEqual(eagle_call.voice.voice_id, "Algenib")
        self.assertEqual(eagle_call.voice.pitch_semitones, -0.5)
        self.assertEqual(eagle_call.dsp.modality, Modality.RADIO)
        self.assertEqual(eagle_call.dsp.highpass_hz, 350)
        self.assertEqual(eagle_call.dsp.lowpass_hz, 3200)

        # Changing Bob's voice actor later automatically updates both Stranger and Eagle!
        self.registry.entities["bob_johnson"].voice.voice_id = "Enceladus"
        self.assertEqual(self.registry.resolve("Орел", chapter_num=5).voice.voice_id, "Enceladus")
        self.assertEqual(self.registry.resolve("Незнакомец", chapter_num=2).voice.voice_id, "Enceladus")

        # Zero false-positive voice overlap warnings
        self.assertEqual(self.registry.find_voice_overlaps(), [])

    def test_chapter_scoped_generic_tag_disambiguation(self) -> None:
        # E.g. "МАЙОР" in Ch 1..4 is Garrison Major Lecomb, while "МАЙОР" in Ch 25..26 is Rayker
        self.registry.add_entity(
            CharacterEntity(
                entity_id="major_lecomb",
                canonical_name="Майор Лекомб",
                gender="male",
                role_tier=RoleTier.SUPPORTING,
                voice=VoiceProfile(voice_id="Charon"),
            )
        )
        self.registry.add_entity(
            CharacterEntity(
                entity_id="rayker",
                canonical_name="Полковник Рейкер",
                gender="male",
                role_tier=RoleTier.MAJOR,
                voice=VoiceProfile(voice_id="Enceladus"),
            )
        )
        self.registry.add_entity(
            CharacterEntity(
                entity_id="generic_major",
                canonical_name="Майор",
            )
        )

        self.registry.merge_entities(
            "generic_major", "major_lecomb", chapter_range=(1, 4), notes="Earth garrison recruiter"
        )
        self.registry.merge_entities(
            "generic_major", "rayker", chapter_range=(25, 26), notes="Rayker before promotion"
        )

        ch1_major = self.registry.resolve("МАЙОР", chapter_num=1)
        ch25_major = self.registry.resolve("МАЙОР", chapter_num=25)
        self.assertEqual(ch1_major.entity_id, "major_lecomb")
        self.assertEqual(ch1_major.voice.voice_id, "Charon")
        self.assertEqual(ch25_major.entity_id, "rayker")
        self.assertEqual(ch25_major.voice.voice_id, "Enceladus")


if __name__ == "__main__":
    unittest.main()
