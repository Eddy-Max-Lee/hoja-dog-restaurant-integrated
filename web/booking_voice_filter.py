"""Suppress sustained accompaniment in VOAI clerk clips before caching."""
import io
import wave

import numpy as np


def _reduce_tones(samples, rate):
    # 160 ms Hann frames distinguish the sustained notes from moving speech.
    hop = rate // 50
    size = 8 * hop
    window = np.hanning(size)
    padded = np.pad(samples, (size, size))
    frames = np.lib.stride_tricks.sliding_window_view(padded, size)[::hop]
    spectrum = np.fft.rfft(frames * window)
    frequencies = np.fft.rfftfreq(size, 1 / rate)
    low = frequencies < 1100
    magnitude = np.abs(spectrum[:, low]) / (window.sum() / 2)

    # Estimate the local floor per bin over 0.6 s. Limit subtraction near
    # strong syllables, even when the voice crosses a background note.
    neighborhood = np.lib.stride_tricks.sliding_window_view(
        np.pad(magnitude, ((15, 15), (0, 0)), mode="edge"), 31, axis=0
    )
    floor = np.percentile(neighborhood, 35, axis=-1)
    persistent = np.minimum(2.0 * floor, 0.045)
    gain = np.clip(1 - (persistent / (magnitude + 1e-9)) ** 2, 0.07, 1)
    spectrum[:, low] *= gain
    spectrum[:, frequencies < 65] = 0

    # Keep soft consonants intact. Reduce residual music in speech gaps.
    speech = np.sqrt(np.sum(np.abs(spectrum[:, frequencies >= 500]) ** 2, axis=1)) / window.sum()
    envelope = np.clip((speech - 0.0008) / 0.0035, 0, 1)
    envelope = np.convolve(envelope, [0.1, 0.2, 0.4, 0.2, 0.1], mode="same")
    spectrum *= (0.16 + 0.84 * envelope[:, None])

    restored = np.fft.irfft(spectrum) * window
    result = np.zeros_like(padded)
    for i, frame in enumerate(restored):
        result[i * hop:i * hop + size] += frame
    return result[size:-size] / (np.sum(window ** 2) / hop)


def filter_voai_wav(raw):
    """Return original bytes for unsupported formats. Preserve timing and pitch."""
    try:
        with wave.open(io.BytesIO(raw)) as src:
            rate = src.getframerate()
            count = src.getnframes()
            if (src.getnchannels() != 1 or src.getsampwidth() != 2
                    or rate not in (16000, 22050, 24000, 44100, 48000)
                    or not rate // 4 <= count <= rate * 90):
                return raw
            pcm = src.readframes(count)
            if len(pcm) != count * 2:
                return raw
    except (wave.Error, EOFError):
        return raw
    samples = np.frombuffer(pcm, dtype="<i2") / 32768.0
    # Bound FFT and percentile working memory for long lines. An overlap
    # covers both the analysis window and the local noise estimate.
    clean = np.empty_like(samples)
    hop = rate // 50
    for start in range(0, count, 250 * hop):
        end = min(count, start + 250 * hop)
        left = max(0, start - 32 * hop)
        block = _reduce_tones(samples[left:end + 32 * hop], rate)
        clean[start:end] = block[start - left:end - left]
    output = io.BytesIO()
    with wave.open(output, "wb") as dst:
        dst.setparams((1, 2, rate, count, "NONE", "not compressed"))
        dst.writeframes(np.clip(np.rint(clean * 32768), -32768, 32767).astype("<i2").tobytes())
    return output.getvalue()
