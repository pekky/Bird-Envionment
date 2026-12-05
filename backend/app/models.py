from datetime import datetime

from pydantic import BaseModel


class Clip(BaseModel):
    device: str
    received_at: datetime
    duration: float
    sample_rate: int
    peak_dbfs: float | None
    waveform: list[float]


class Bird(BaseModel):
    chinese_name: str | None
    common_name: str
    scientific_name: str
    confidence: float
    start_time: float
    end_time: float


class Detection(BaseModel):
    id: str
    clip: Clip
    bird: Bird
