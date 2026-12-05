"""説明欄のボイスのクレジットが、実際に音声を作ったエンジンに合うこと（bot-tan-convo#6）。"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "shorts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from common import voice  # noqa: E402


class VoiceCreditTest(unittest.TestCase):
    def setUp(self):
        voice._engines_used.clear()

    def tearDown(self):
        voice._engines_used.clear()

    def test_irodori_only_credits_original_voice(self):
        text = voice.voice_credit({"irodori"})
        self.assertIn("オリジナルボイス", text)
        self.assertIn("Irodori-TTS", text)
        self.assertNotIn("春日部つむぎ", text)

    def test_fallback_adds_voicevox(self):
        text = voice.voice_credit({"irodori", "voicevox"})
        self.assertIn("オリジナルボイス", text)
        self.assertIn("VOICEVOX:春日部つむぎ", text)

    def test_voicevox_only(self):
        self.assertEqual(voice.voice_credit({"voicevox"}), "ボイス: VOICEVOX:春日部つむぎ")

    def test_unknown_credits_both(self):
        # 配信の概要欄のように先に書くときは、VOICEVOX の表記を落とさない
        with mock.patch.object(voice, "TTS_ENGINE", "irodori"):
            text = voice.voice_credit()
        self.assertIn("オリジナルボイス", text)
        self.assertIn("VOICEVOX:春日部つむぎ", text)

    def test_synthesize_records_engine(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(voice, "TTS_ENGINE", "irodori"), \
                mock.patch.object(voice, "_irodori_wav", return_value=b"RIFF"):
            voice.synthesize("こんにちは", Path(tmp) / "a.wav")
        self.assertEqual(voice.engines_used(), {"irodori"})

    def test_warmup_is_not_counted(self):
        with mock.patch.object(voice, "synthesize",
                               side_effect=lambda *a, **k: voice._engines_used.add("voicevox") or "voicevox"):
            voice.warmup()
        self.assertEqual(voice.engines_used(), set())

    def test_description_uses_engines_of_this_run(self):
        import description
        voice._engines_used.add("irodori")
        text = description.build_description()
        self.assertIn("オリジナルボイス", text)
        self.assertNotIn("春日部つむぎ", text)


if __name__ == "__main__":
    unittest.main()
