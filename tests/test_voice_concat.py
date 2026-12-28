"""TTS チャンク結合（端の無音トリム + 固定の間）のテスト。"""
from __future__ import annotations

import math
import os
import tempfile
import unittest
import wave
from array import array

from agents.voice_concat import (
    EDGE_MARGIN_MS,
    JOIN_PAUSE_MS,
    concat_wav,
)

FRAMERATE = 24000
AMPLITUDE = 10000
TONE_SEC = 0.5
LEAD_SEC = 0.05
TAIL_SEC = 0.15


def _tone(seconds: float, freq: float = 440.0) -> list[int]:
    n = int(FRAMERATE * seconds)
    # 先頭・末尾が 0 にならないよう位相をずらす（トリム境界を厳密に検証するため）
    return [
        int(AMPLITUDE * math.sin(2 * math.pi * freq * i / FRAMERATE + 0.5))
        for i in range(n)
    ]


def _write_wav(path: str, samples: list[int], framerate: int = FRAMERATE) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(framerate)
        w.writeframes(array("h", samples).tobytes())


def _read_wav(path: str) -> tuple[list[int], int]:
    with wave.open(path, "rb") as w:
        framerate = w.getframerate()
        raw = w.readframes(w.getnframes())
    samples = array("h")
    samples.frombytes(raw)
    return list(samples), framerate


class ConcatWavTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_part(self, name: str, tone: list[int]) -> str:
        path = os.path.join(self.tmp, name)
        lead = [0] * int(FRAMERATE * LEAD_SEC)
        tail = [0] * int(FRAMERATE * TAIL_SEC)
        _write_wav(path, lead + tone + tail)
        return path

    def test_two_parts_trimmed_with_fixed_pause(self) -> None:
        tone = _tone(TONE_SEC)
        p1 = self._make_part("p1.wav", tone)
        p2 = self._make_part("p2.wav", tone)
        out = os.path.join(self.tmp, "out.wav")

        timeline = concat_wav([p1, p2], out)
        samples, framerate = _read_wav(out)

        # トリム後の長さ: トーン + 前後 margin（lead/tail は margin より長い）
        margin = int(framerate * EDGE_MARGIN_MS / 1000)
        trimmed_len = len(tone) + 2 * margin
        pause_len = int(framerate * JOIN_PAUSE_MS / 1000)

        # 全体長 = 2 * trimmed + pause (± 1 frame)
        self.assertAlmostEqual(
            len(samples), 2 * trimmed_len + pause_len, delta=1
        )

        # 挿入された間は 0.4s の無音 (± 10ms)
        pause_start = trimmed_len
        pause = samples[pause_start : pause_start + pause_len]
        self.assertTrue(all(s == 0 for s in pause))
        self.assertAlmostEqual(
            len(pause) / framerate, JOIN_PAUSE_MS / 1000, delta=0.01
        )

        # 前後のトーンは壊れていない
        self.assertEqual(samples[margin : margin + len(tone)], tone)
        second_start = trimmed_len + pause_len
        self.assertEqual(
            samples[second_start + margin : second_start + margin + len(tone)],
            tone,
        )

        # 返り値のタイムラインは音声の実際の位置と一致する
        self.assertEqual(len(timeline), 2)
        self.assertAlmostEqual(
            timeline[0] / 1000, second_start / framerate, delta=1 / framerate
        )
        self.assertAlmostEqual(
            sum(timeline) / 1000, len(samples) / framerate, delta=1 / framerate
        )

    def test_single_part_is_copied_unchanged(self) -> None:
        tone = _tone(TONE_SEC)
        p1 = self._make_part("p1.wav", tone)
        out = os.path.join(self.tmp, "out.wav")

        timeline = concat_wav([p1], out)

        with open(p1, "rb") as f:
            src = f.read()
        with open(out, "rb") as f:
            dst = f.read()
        self.assertEqual(src, dst)
        self.assertEqual(len(timeline), 1)
        self.assertAlmostEqual(
            timeline[0] / 1000, (len(tone) + int(FRAMERATE * (LEAD_SEC + TAIL_SEC))) / FRAMERATE,
            delta=0.002,
        )

    def test_all_zero_part_gets_pause(self) -> None:
        p1 = os.path.join(self.tmp, "z1.wav")
        p2 = os.path.join(self.tmp, "z2.wav")
        _write_wav(p1, [0] * 2400)
        _write_wav(p2, [0] * 2400)
        out = os.path.join(self.tmp, "out.wav")

        timeline = concat_wav([p1, p2], out)
        samples, framerate = _read_wav(out)

        pause_len = int(framerate * JOIN_PAUSE_MS / 1000)
        self.assertEqual(len(samples), 2400 * 2 + pause_len)
        self.assertEqual(timeline, [100 + JOIN_PAUSE_MS, 100])

    def test_mismatched_rate_raises(self) -> None:
        p1 = os.path.join(self.tmp, "a.wav")
        p2 = os.path.join(self.tmp, "b.wav")
        _write_wav(p1, _tone(0.1), framerate=24000)
        _write_wav(p2, _tone(0.1), framerate=16000)
        out = os.path.join(self.tmp, "out.wav")

        with self.assertRaises(ValueError):
            concat_wav([p1, p2], out)

    def test_non_16bit_raises(self) -> None:
        p1 = os.path.join(self.tmp, "a.wav")
        with wave.open(p1, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(1)
            w.setframerate(FRAMERATE)
            w.writeframes(bytes([128] * 100))
        out = os.path.join(self.tmp, "out.wav")

        with self.assertRaises(ValueError):
            concat_wav([p1], out)


if __name__ == "__main__":
    unittest.main()
