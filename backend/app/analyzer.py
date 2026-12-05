import io
import json
import math
import wave
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from .config import DATA, Settings
from .models import Bird, Clip
from .noise import NoiseReducer

MODEL_RATE = 48_000
MIN_DURATION = 1.5
MAX_DURATION = 15
MAX_BYTES = 6 * 1024 * 1024
WAVEFORM_BINS = 64


def decode_wav(body: bytes) -> tuple[np.ndarray, int]:
    try:
        with wave.open(io.BytesIO(body)) as wav:
            rate = wav.getframerate()
            frames = wav.getnframes()
            channels = wav.getnchannels()
            if wav.getsampwidth() != 2 or channels not in (1, 2):
                raise ValueError("请上传 16-bit 单声道或双声道 PCM WAV。")
            if not 8_000 <= rate <= 96_000:
                raise ValueError("WAV 采样率须在 8–96 kHz。")
            if not MIN_DURATION <= frames / rate <= MAX_DURATION:
                raise ValueError("请选择 1.5–15 秒的 WAV 片段。")
            raw = wav.readframes(frames)
            if len(raw) != frames * channels * 2:
                raise ValueError("WAV 数据不完整。")
    except (wave.Error, EOFError, OverflowError) as exc:
        raise ValueError("无法读取 WAV。请使用 16-bit PCM WAV。") from exc

    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    return samples.reshape(-1, channels).mean(axis=1) / 32768, rate


def signal_summary(samples: np.ndarray) -> tuple[float | None, list[float]]:
    magnitude = np.abs(samples)
    peak = float(np.max(magnitude))
    if peak == 0:
        return None, [0.0] * WAVEFORM_BINS
    peaks = [float(np.max(part)) for part in np.array_split(magnitude, WAVEFORM_BINS)]
    # Normalize the display to the clip peak. Report the actual peak separately.
    return round(20 * math.log10(peak), 1), [round(value / peak, 3) for value in peaks]


class BirdAnalyzer:
    def __init__(self, settings: Settings, names_path: Path):
        from birdnetlib import RecordingBuffer
        from birdnetlib.analyzer import Analyzer

        self.settings = settings
        self.model = Analyzer()
        self.noise_reducer = NoiseReducer(DATA / "models" / "yamnet.tflite")
        self.recording_type = RecordingBuffer
        self.names = json.loads(names_path.read_text(encoding="utf-8"))

    def identify(self, samples: np.ndarray, clip: Clip, *, min_conf: float | None = None) -> Bird | None:
        if clip.peak_dbfs is None:
            return None

        samples = self.noise_reducer.prepare(samples, clip.sample_rate)
        divisor = math.gcd(clip.sample_rate, MODEL_RATE)
        model_samples = resample_poly(samples, MODEL_RATE // divisor, clip.sample_rate // divisor)
        recording = self.recording_type(
            self.model,
            model_samples,
            MODEL_RATE,
            min_conf=self.settings.min_conf if min_conf is None else min_conf,
            lat=self.settings.latitude,
            lon=self.settings.longitude,
            date=clip.received_at.astimezone(self.settings.timezone),
        )
        recording.analyze()
        result = max(
            (item for item in recording.detections
             if " " in item["scientific_name"] and item["scientific_name"] != item["common_name"]),
            key=lambda item: item["confidence"],
            default=None,
        )
        if result is None:
            return None

        return Bird(
            chinese_name=self.names.get(result["scientific_name"]),
            common_name=result["common_name"],
            scientific_name=result["scientific_name"],
            confidence=result["confidence"],
            start_time=result["start_time"],
            end_time=min(result["end_time"], clip.duration),
        )
