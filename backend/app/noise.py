"""Conservative noise reduction for bird recognition. The archived WAV is untouched."""

import math
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from scipy.ndimage import uniform_filter
from scipy.signal import ShortTimeFFT, butter, resample_poly, sosfiltfilt

EVENT_RATE = 16_000
LOW_RUMBLE_HZ = 180
CATEGORIES = (
    ("Speech", "Child speech, kid speaking", "Conversation", "Narration, monologue",
     "Hubbub, speech noise, speech babble"),
    ("Vehicle", "Motor vehicle (road)", "Car", "Traffic noise, roadway noise", "Engine"),
    ("Wind", "Wind noise (microphone)"),
    ("Bird", "Bird vocalization, bird call, bird song", "Chirp, tweet", "Coo"),
)


class NoiseReducer:
    def __init__(self, model_path: Path):
        from tensorflow import lite

        self.model = lite.Interpreter(model_path=str(model_path), num_threads=1)
        self.model.allocate_tensors()
        input_tensor, = self.model.get_input_details()
        output_tensor, = self.model.get_output_details()
        self.input_index = input_tensor["index"]
        self.output_index = output_tensor["index"]
        self.frame_size = int(input_tensor["shape"][-1])
        with ZipFile(model_path) as package:
            labels = package.read("yamnet_label_list.txt").decode("utf-8").splitlines()
        self.category_indices = [
            tuple(labels.index(label) for label in group) for group in CATEGORIES
        ]

    def _event_scores(self, samples: np.ndarray, rate: int) -> tuple[np.ndarray, np.ndarray]:
        divisor = math.gcd(rate, EVENT_RATE)
        mono = resample_poly(samples, EVENT_RATE // divisor, rate // divisor)
        peak = float(np.max(np.abs(mono)))
        mono = np.clip(mono * min(12.0, 0.85 / max(peak, 1e-6)), -1, 1)
        last = len(mono) - self.frame_size
        starts = list(range(0, last + 1, self.frame_size // 2))
        if starts[-1] != last:
            starts.append(last)

        scores = []
        for start in starts:
            frame = mono[start:start + self.frame_size]
            self.model.set_tensor(self.input_index, frame)
            self.model.invoke()
            output = self.model.get_tensor(self.output_index).reshape(-1)
            scores.append([np.max(output[list(indices)]) for indices in self.category_indices])
        centers = (np.array(starts) + self.frame_size / 2) / EVENT_RATE
        return centers, np.array(scores)

    def prepare(self, samples: np.ndarray, rate: int) -> np.ndarray:
        highpass = butter(4, LOW_RUMBLE_HZ, btype="highpass", fs=rate, output="sos")
        filtered = sosfiltfilt(highpass, samples).astype(np.float32)
        frame_size = int(round(0.032 * rate))
        transform = ShortTimeFFT(np.hanning(frame_size), frame_size // 4, rate)
        spectrum = transform.stft(filtered)
        magnitude = np.abs(spectrum)
        floor = np.quantile(magnitude, 0.20, axis=1, keepdims=True)
        # A partial spectral gate leaves quieter calls audible alongside steady noise.
        gain = np.maximum(0.42, 1 - 1.1 * floor / np.maximum(magnitude, 1e-7))
        gain = uniform_filter(gain, size=(3, 5))

        centers, scores = self._event_scores(samples, rate)
        speech, traffic, wind, bird = scores.T
        retain_birds = np.clip(1 - 1.4 * bird, 0.30, 1)
        speech = 0.90 * np.clip((speech - 0.48) / 0.50, 0, 1) * retain_birds
        traffic = 0.72 * np.clip((traffic - 0.24) / 0.65, 0, 1)
        wind = 0.72 * np.clip((wind - 0.23) / 0.63, 0, 1)
        times = transform.t(len(filtered))
        frequencies = transform.f
        speech_band = np.clip((frequencies - 120) / 140, 0, 1) * np.clip((4500 - frequencies) / 1600, 0, 1)
        for amount, band in (
            (speech, speech_band),
            (traffic, np.exp(-np.square(frequencies / 1000))),
            (wind, np.exp(-np.square(frequencies / 620))),
        ):
            gain *= 1 - np.outer(band, np.interp(times, centers, amount))

        cleaned = transform.istft(spectrum * gain, k1=len(samples))
        return np.clip(cleaned, -1, 1).astype(np.float32)
