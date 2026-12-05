from dataclasses import dataclass
from os import getenv
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parents[1]
DATA = BACKEND / "data"
STATIC = BACKEND / "static"
RECORDINGS = DATA / "recordings"

load_dotenv(BACKEND.parent / ".env")


@dataclass(frozen=True)
class Settings:
    min_conf: float
    latitude: float | None
    longitude: float | None
    timezone: ZoneInfo

    @classmethod
    def from_env(cls):
        min_conf = float(getenv("MIN_CONF", "0.60"))
        if not 0.01 <= min_conf <= 0.99:
            raise ValueError("MIN_CONF must be between 0.01 and 0.99")
        lat = getenv("LAT", "").strip()
        lon = getenv("LON", "").strip()
        if bool(lat) != bool(lon):
            raise ValueError("Set both LAT and LON, or leave both blank")
        if lat and not (-90 <= float(lat) <= 90 and -180 <= float(lon) <= 180):
            raise ValueError("LAT or LON is out of range")
        return cls(
            min_conf,
            float(lat) if lat else None,
            float(lon) if lon else None,
            ZoneInfo(getenv("TZ", "Asia/Shanghai")),
        )
