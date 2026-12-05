import logging
from collections.abc import Mapping
from pathlib import Path

from .models import Bird, Clip, Detection

LOGGER = logging.getLogger(__name__)
HISTORY_LIMIT = 20


class Recordings:
    def __init__(self, directory: Path, chinese_names: Mapping[str, str] | None = None):
        self.directory = directory
        self.chinese_names = chinese_names or {}
        directory.mkdir(parents=True, exist_ok=True)
        self.recent = []
        for path in directory.glob("*.json"):
            try:
                detection = self.find(path.stem)
                if detection is not None:
                    self.recent.append(detection)
            except (OSError, ValueError):
                LOGGER.warning("Could not load recording metadata: %s", path)
        self.recent.sort(key=lambda item: item.clip.received_at, reverse=True)
        del self.recent[HISTORY_LIMIT:]

    def original_path(self, recording_id: str) -> Path:
        return self.directory / "originals" / recording_id[:2] / f"{recording_id}.wav"

    def audio_path(self, recording_id: str) -> Path:
        legacy = self.directory / f"{recording_id}.wav"
        return legacy if legacy.is_file() else self.original_path(recording_id)

    def detection_path(self, recording_id: str) -> Path:
        return self.directory / f"{recording_id}.json"

    def find(self, recording_id: str) -> Detection | None:
        try:
            detection = Detection.model_validate_json(self.detection_path(recording_id).read_bytes())
        except FileNotFoundError:
            return None
        if detection.id == recording_id and self.audio_path(recording_id).is_file():
            name = self.chinese_names.get(detection.bird.scientific_name)
            if name:
                detection.bird.chinese_name = name
            return detection
        return None

    @staticmethod
    def _write(path: Path, data: bytes):
        pending = path.with_name(path.name + ".tmp")
        try:
            pending.write_bytes(data)
            pending.replace(path)
        except OSError:
            pending.unlink(missing_ok=True)
            raise

    def archive_original(self, recording_id: str, clip: Clip, body: bytes) -> Clip | None:
        wav = self.original_path(recording_id)
        metadata = wav.with_suffix(".json")
        if wav.is_file():
            if wav.read_bytes() != body:
                return None
            if metadata.is_file():
                previous = Clip.model_validate_json(metadata.read_bytes())
                return previous if previous.device == clip.device else None
        else:
            wav.parent.mkdir(parents=True, exist_ok=True)
            self._write(wav, body)
        self._write(metadata, clip.model_dump_json().encode("utf-8"))
        return clip

    def save(self, clip: Clip, bird: Bird, recording_id: str) -> Detection:
        detection = Detection(id=recording_id, clip=clip, bird=bird)
        self._write(self.detection_path(recording_id), detection.model_dump_json().encode("utf-8"))
        return detection

    def remember(self, detection: Detection):
        self.recent.insert(0, detection)
        del self.recent[HISTORY_LIMIT:]
