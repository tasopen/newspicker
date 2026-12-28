"""TTS 品質ガードの再生成制御テスト。"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
import wave
from unittest import mock

from scripts import run_pipeline


def _make_wav_bytes(duration_ms: int, rate: int = 24000) -> bytes:
    """指定ミリ秒の無音 WAV バイト列を生成する。"""
    frames = int(rate * duration_ms / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


class _FakeSynthesize:
    """呼び出しごとに指定した再生時間の WAV を書き出すモック。"""

    def __init__(self, durations_ms: list[int]) -> None:
        self.durations_ms = list(durations_ms)
        self.calls: list[str] = []

    def __call__(
        self,
        script: str,
        output_path: str,
        meta_path: str = "config/podcast_meta.yml",
        debug: bool = False,
        output_format: str = "mp3",
    ) -> str:
        self.calls.append(output_path)
        dur = self.durations_ms[len(self.calls) - 1]
        with open(output_path, "wb") as f:
            f.write(_make_wav_bytes(dur))
        return output_path


class DurationGuardRegenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.part_path = os.path.join(self.tmpdir.name, "part1.wav")
        self.meta = {
            "furigana_conversion": False,
            "tts_duration_guard": {
                "enabled": True,
                "expected_chars_per_second": 6.0,
                "max_speed_multiplier": 1.3,
                "min_chars": 80,
                "max_regenerations": 2,
            },
        }
        # 300 文字相当の台本（空白なし）
        self.script = "あ" * 300

    def _run(self, durations_ms: list[int]) -> tuple[int, _FakeSynthesize]:
        fake = _FakeSynthesize(durations_ms)
        with mock.patch.object(run_pipeline, "synthesize", fake):
            dur_ms = run_pipeline._synthesize_with_duration_guard(
                self.script, self.part_path, 1, self.meta, False
            )
        return dur_ms, fake

    def test_normal_first_attempt_does_not_regenerate(self) -> None:
        dur_ms, fake = self._run([50_000])
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(dur_ms, 50_000)
        self.assertTrue(os.path.exists(self.part_path))

    def test_abnormal_then_normal_adopts_second_wav(self) -> None:
        dur_ms, fake = self._run([30_000, 50_000])
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(dur_ms, 50_000)
        # 採用された WAV の再生時間と一致する
        with open(self.part_path, "rb") as f:
            from agents.voice import _wav_exact_duration_ms

            self.assertEqual(_wav_exact_duration_ms(f.read()), 50_000)

    def test_abnormal_three_times_raises_and_removes_wav(self) -> None:
        with self.assertRaises(RuntimeError):
            self._run([30_000, 30_000, 30_000])
        self.assertFalse(os.path.exists(self.part_path))

    def test_guard_disabled_skips_regeneration(self) -> None:
        self.meta["tts_duration_guard"]["enabled"] = False
        dur_ms, fake = self._run([30_000])
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(dur_ms, 30_000)

    def test_short_chunk_is_not_regenerated(self) -> None:
        self.script = "あ" * 50
        dur_ms, fake = self._run([1_000])
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(dur_ms, 1_000)


class RegenerateEpisodeGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.wav_path = os.path.join(self.tmpdir.name, "part1.wav")
        self.meta = {
            "furigana_conversion": False,
            "tts_duration_guard": {
                "enabled": True,
                "expected_chars_per_second": 6.0,
                "max_speed_multiplier": 1.3,
                "min_chars": 80,
                "max_regenerations": 2,
            },
        }
        self.script = "あ" * 300

    def _run(self, durations_ms: list[int]) -> tuple[int, _FakeSynthesize]:
        from scripts import regenerate_episode

        fake = _FakeSynthesize(durations_ms)
        with mock.patch.object(regenerate_episode, "synthesize", fake):
            dur_ms = regenerate_episode.synthesize_segment(
                self.script, self.wav_path, 1, 1, False, meta=self.meta
            )
        return dur_ms, fake

    def test_normal_first_attempt_does_not_regenerate(self) -> None:
        dur_ms, fake = self._run([50_000])
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(dur_ms, 50_000)

    def test_abnormal_then_normal_adopts_second_wav(self) -> None:
        dur_ms, fake = self._run([30_000, 50_000])
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(dur_ms, 50_000)

    def test_abnormal_three_times_raises_and_removes_wav(self) -> None:
        with self.assertRaises(RuntimeError):
            self._run([30_000, 30_000, 30_000])
        self.assertFalse(os.path.exists(self.wav_path))

    def test_guard_disabled_skips_regeneration(self) -> None:
        self.meta["tts_duration_guard"]["enabled"] = False
        dur_ms, fake = self._run([30_000])
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(dur_ms, 30_000)


if __name__ == "__main__":
    unittest.main()
