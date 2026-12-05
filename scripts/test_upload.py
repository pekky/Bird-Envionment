"""Upload a short PCM WAV excerpt using the same endpoint as the ESP32."""

import argparse
import io
import json
import sys
import wave
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def excerpt(path: str, start: float, seconds: float) -> bytes:
    with wave.open(path, "rb") as source:
        rate = source.getframerate()
        if start < 0 or not 1.5 <= seconds <= 15:
            raise ValueError("--start must be non-negative and --seconds must be 1.5–15.")
        source.setpos(round(start * rate))
        frames = source.readframes(round(seconds * rate))
        if len(frames) < 1.5 * rate * source.getnchannels() * source.getsampwidth():
            raise ValueError("The selected excerpt contains less than 1.5 seconds of audio.")
        output = io.BytesIO()
        with wave.open(output, "wb") as target:
            target.setparams(source.getparams())
            target.writeframes(frames)
    return output.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", help="16-bit PCM WAV recording")
    parser.add_argument("--start", type=float, default=0, help="Start offset in seconds")
    parser.add_argument("--seconds", type=float, default=3, help="Clip length in seconds")
    parser.add_argument("--url", default="http://127.0.0.1:8000/api/upload")
    args = parser.parse_args()
    try:
        body = excerpt(args.wav, args.start, args.seconds)
        request = Request(args.url, data=body, headers={
            "Content-Type": "audio/wav",
            "X-Test-Source": "script",
        })
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
        # The dashboard consumes the waveform. The terminal only needs the result.
        result["clip"].pop("waveform", None)
        if result["detection"]:
            result["detection"]["clip"].pop("waveform", None)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1
    except (URLError, OSError, ValueError, wave.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
