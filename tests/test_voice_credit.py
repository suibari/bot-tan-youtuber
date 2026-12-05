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
        self.enterContext(mock.patch.object(voice, "_voice_sources", set()))
        self.enterContext(mock.patch.object(voice, "TTS_ENGINE", "irodori"))
        self.enterContext(mock.patch.object(voice, "IRODORI_VOICE", "bottan_qc2"))
        self.enterContext(mock.patch.object(voice, "IRODORI_HOOK_VOICE", "bottan_qc2"))

    def test_irodori_only_credits_original_voice(self):
        voice._voice_sources.add(("irodori", "bottan_qc2"))
        text = voice.voice_credit(recorded=True)
        self.assertIn("オリジナルボイス", text)
        self.assertIn("Irodori-TTS", text)
        self.assertNotIn("春日部つむぎ", text)

    def test_fallback_adds_voicevox(self):
        voice._voice_sources.update({("irodori", "bottan_qc2"), ("voicevox", None)})
        text = voice.voice_credit(recorded=True)
        self.assertIn("オリジナルボイス", text)
        self.assertIn("VOICEVOX:春日部つむぎ", text)

    def test_voicevox_only(self):
        voice._voice_sources.add(("voicevox", None))
        self.assertEqual(voice.voice_credit(recorded=True), "ボイス: VOICEVOX:春日部つむぎ")

    def test_unknown_credits_both(self):
        # 配信の概要欄のように先に書くときは、VOICEVOX の表記を落とさない
        text = voice.voice_credit(recorded=True)
        self.assertIn("オリジナルボイス", text)
        self.assertIn("VOICEVOX:春日部つむぎ", text)

    def test_synthesize_records_engine(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(voice, "_irodori_wav", return_value=b"RIFF"):
            voice.synthesize("こんにちは", Path(tmp) / "a.wav")
        self.assertEqual(voice._voice_sources, {("irodori", "bottan_qc2")})

    def test_warmup_is_not_counted(self):
        with mock.patch.object(voice, "_irodori_wav", return_value=b"RIFF"):
            voice.warmup()
        self.assertEqual(voice._voice_sources, set())

    def test_description_uses_engines_of_this_run(self):
        import description
        voice._voice_sources.add(("irodori", "bottan_qc2"))
        text = description.build_description()
        self.assertIn("オリジナルボイス", text)
        self.assertNotIn("春日部つむぎ", text)

    def test_legacy_voice_is_not_credited_as_original(self):
        import description
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(voice, "IRODORI_VOICE", "tsumugi"), \
                mock.patch.object(voice, "_irodori_wav", return_value=b"RIFF") as wav:
            voice.synthesize("こんにちは", Path(tmp) / "a.wav")
        self.assertEqual(wav.call_args.kwargs["voice_name"], "tsumugi")
        text = description.build_description()
        self.assertIn("ボイス: Irodori-TTS", text)
        self.assertNotIn("オリジナルボイス", text)
        self.assertNotIn("Qwen3-TTS", text)

    def test_hook_uses_its_own_voice_credit(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(voice, "IRODORI_VOICE", "tsumugi"), \
                mock.patch.object(voice, "_irodori_wav", return_value=b"RIFF"):
            voice.synthesize("こんにちは", Path(tmp) / "hook.wav", voice.HOOK_VOICE_PARAMS)
            self.assertIn("オリジナルボイス", voice.voice_credit(recorded=True))
            self.assertNotIn("別の参照音声", voice.voice_credit(recorded=True))
            voice.synthesize("本文です", Path(tmp) / "body.wav")
        self.assertIn("オリジナルボイス", voice.voice_credit(recorded=True))
        self.assertIn("別の参照音声", voice.voice_credit(recorded=True))

if __name__ == "__main__":
    unittest.main()
