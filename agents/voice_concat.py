"""TTS チャンク WAV の結合（端の無音を落として固定の間を挿入する）。

各パートは別々の TTS リクエストで生成されるため、結合部の無音はモデルの
出力次第で変動する。ここでは各パートの前後の無音をトリムし、パート間に
固定長（JOIN_PAUSE_MS）の無音を挿入して結合する。
"""
from __future__ import annotations

import shutil
import sys
import wave
from array import array

JOIN_PAUSE_MS = 400
EDGE_MARGIN_MS = 30
SILENCE_THRESHOLD_DB = -40.0


def _read_wav(wav_path: str) -> tuple[array, tuple[int, int, int]]:
    """WAV を読み、(samples, (nchannels, sampwidth, framerate)) を返す。"""
    with wave.open(wav_path, "rb") as w:
        nchannels = w.getnchannels()
        sampwidth = w.getsampwidth()
        framerate = w.getframerate()
        raw = w.readframes(w.getnframes())
    if sampwidth != 2:
        raise ValueError(
            f"16-bit PCM のみ対応しています: {wav_path} (sampwidth={sampwidth})"
        )
    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples, (nchannels, sampwidth, framerate)


def _trim(wav_path: str) -> tuple[array, tuple[int, int, int]]:
    """パートの前後の無音をトリムして返す。

    しきい値はピークに対する相対値（SILENCE_THRESHOLD_DB）。
    音声の開始・終了の前後に EDGE_MARGIN_MS の余白を残す。
    全ゼロのパートはそのまま返す。
    """
    samples, params = _read_wav(wav_path)
    nchannels, _sampwidth, framerate = params
    n = len(samples)
    if n == 0:
        return samples, params

    peak = max(max(samples), -min(samples))
    if peak == 0:
        return samples, params

    threshold = peak * (10.0 ** (SILENCE_THRESHOLD_DB / 20.0))
    head = 0
    while head < n and abs(samples[head]) <= threshold:
        head += 1
    tail = n - 1
    while tail >= 0 and abs(samples[tail]) <= threshold:
        tail -= 1
    if head > tail:
        return samples, params

    margin = int(framerate * EDGE_MARGIN_MS / 1000) * nchannels
    start = max(0, head - margin)
    end = min(n, tail + 1 + margin)
    return samples[start:end], params


def _duration_ms(sample_count: int, framerate: int, nchannels: int) -> int:
    return round(sample_count / framerate / nchannels * 1000)


def concat_wav(wav_paths: list[str], output_path: str) -> list[int]:
    """複数の WAV を結合して output_path に保存し、各パートの長さ(ms)を返す。

    各パートの前後の無音をトリムし、パート間に JOIN_PAUSE_MS の無音を挿入する。
    返り値の各要素は「トリム後の長さ + 後続の間（最後のパートは間なし）」で、
    結合後の音声タイムラインと一致する。パートが1つの場合はトリムも間も
    挿入せず、そのままコピーする。
    """
    if not wav_paths:
        raise ValueError("wav_paths is empty")

    if len(wav_paths) == 1:
        samples, (nchannels, _sampwidth, framerate) = _read_wav(wav_paths[0])
        shutil.copyfile(wav_paths[0], output_path)
        return [_duration_ms(len(samples), framerate, nchannels)]

    trimmed: list[tuple[array, tuple[int, int, int]]] = []
    for path in wav_paths:
        trimmed.append(_trim(path))

    first_params = trimmed[0][1]
    for path, (_samples, params) in zip(wav_paths, trimmed):
        if params != first_params:
            raise ValueError(
                f"WAV のフォーマットが一致しません: {path} "
                f"(expected={first_params}, actual={params})"
            )

    nchannels, sampwidth, framerate = first_params
    pause_frames = int(framerate * JOIN_PAUSE_MS / 1000)
    pause_samples = pause_frames * nchannels
    pause = array("h", [0]) * pause_samples

    timeline: list[int] = []
    with wave.open(output_path, "wb") as out:
        out.setnchannels(nchannels)
        out.setsampwidth(sampwidth)
        out.setframerate(framerate)
        last_index = len(trimmed) - 1
        for i, (samples, _params) in enumerate(trimmed):
            if sys.byteorder == "big":
                samples = array("h", samples)
                samples.byteswap()
            out.writeframes(samples.tobytes())
            dur = _duration_ms(len(samples), framerate, nchannels)
            if i < last_index:
                out.writeframes(pause.tobytes())
                dur += JOIN_PAUSE_MS
            timeline.append(dur)
    return timeline

