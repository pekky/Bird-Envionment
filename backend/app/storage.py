import logging
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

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

    def audio_path(self, recording_id: str) -> Path:
        return self.directory / f"{recording_id}.wav"

    def find(self, recording_id: str) -> Detection | None:
        wav = self.audio_path(recording_id)
        try:
            detection = Detection.model_validate_json(wav.with_suffix(".json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        if detection.id == recording_id and wav.is_file():
            name = self.chinese_names.get(detection.bird.scientific_name)
            if name:
                detection.bird.chinese_name = name
            return detection
        return None

    def save(self, clip: Clip, bird: Bird, body: bytes, recording_id: str | None = None) -> Detection:
        detection = Detection(id=recording_id or uuid4().hex, clip=clip, bird=bird)
        wav = self.audio_path(detection.id)
        metadata = wav.with_suffix(".json")
        pending = wav.with_suffix(".tmp")
        try:
            wav.write_bytes(body)
            pending.write_text(detection.model_dump_json(), encoding="utf-8")
            pending.replace(metadata)
        except OSError:
            pending.unlink(missing_ok=True)
            wav.unlink(missing_ok=True)
            raise
        return detection

    def remember(self, detection: Detection):
        self.recent.insert(0, detection)
        del self.recent[HISTORY_LIMIT:]
