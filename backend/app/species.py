"""Look up species introductions and openly licensed photographs from Wikimedia."""

import html
import io
import json
import logging
import re
from collections.abc import Iterator
from functools import cached_property
from itertools import islice
from pathlib import Path
from time import time
from urllib.parse import quote, urlsplit

import requests
from PIL import Image, ImageOps

from .bird_photo import BirdPhotoFramer, frame_photo
from .config import DATA

LOGGER = logging.getLogger(__name__)
HEADERS = {"User-Agent": "BioAcousticNet/0.1 (local bird monitoring dashboard)"}
TIMEOUT = (2, 5)
PARTIAL_CACHE_SECONDS = 900
MAX_PHOTO_BYTES = 3 * 1024 * 1024
PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp"}
IMAGE_HOSTS = {"upload.wikimedia.org", "thumb.wikimedia.org", "static.inaturalist.org",
               "inaturalist-open-data.s3.amazonaws.com"}
SPECIES_ALIASES = {"Streptopelia chinensis": "Spilopelia chinensis"}


def wikipedia_page(language: str, title: str) -> dict:
    params = {
        "action": "query", "format": "json", "formatversion": 2, "titles": title,
        "redirects": 1, "prop": "extracts|pageimages", "exintro": 1,
        "explaintext": 1, "exchars": 255, "piprop": "name", "pilicense": "free",
    }
    if language == "zh":
        params["variant"] = "zh-cn"
    else:
        params["prop"] += "|langlinks"
        params["lllang"] = "zh"
    response = requests.get(f"https://{language}.wikipedia.org/w/api.php",
                            params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    pages = response.json()["query"]["pages"]
    return pages[0] if pages and "missing" not in pages[0] else {}


def commons_photo(title: str) -> dict | None:
    response = requests.get("https://commons.wikimedia.org/w/api.php", params={
        "action": "query", "format": "json", "formatversion": 2, "titles": f"File:{title}",
        "prop": "imageinfo", "iiprop": "url|extmetadata", "iiurlwidth": 640,
        "iiextmetadatafilter": "Artist|LicenseShortName|LicenseUrl",
    }, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    entries = response.json()["query"]["pages"][0].get("imageinfo", [])
    if not entries:
        return None
    image = entries[0]
    metadata = image.get("extmetadata", {})
    artist = html.unescape(re.sub(r"<[^>]*>", "", metadata.get("Artist", {}).get("value", ""))).strip()
    license_name = metadata.get("LicenseShortName", {}).get("value", "")
    if not license_name:
        return None
    return {
        "url": image.get("thumburl") or image["url"],
        "credit": " · ".join(filter(None, [artist, license_name])),
        "source_url": image["descriptionurl"],
    }


def naturalist_photos(name: str) -> Iterator[dict]:
    response = requests.get("https://api.inaturalist.org/v1/observations", params={
        "taxon_name": name, "quality_grade": "research", "photos": "true",
        "photo_license": "cc0,cc-by,cc-by-sa", "per_page": 8,
    }, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    for row in response.json()["results"]:
        if row.get("taxon", {}).get("name") != name:
            continue
        for photo in row.get("photos", []):
            if photo.get("license_code") in {"cc0", "cc-by", "cc-by-sa"} and photo.get("url"):
                yield {
                    "url": photo["url"].split("?", 1)[0].replace("/square.", "/medium."),
                    "credit": photo.get("attribution") or photo["license_code"],
                    "source_url": f"https://www.inaturalist.org/observations/{row['id']}",
                }


def naturalist_photo(name: str) -> dict | None:
    return next(naturalist_photos(name), None)


class SpeciesProfiles:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    def photo_path(self, name: str) -> Path:
        return self.directory / f"{name}.image"

    def featured_path(self, name: str) -> Path:
        return self.directory / f"{name}.featured.jpg"

    @cached_property
    def framer(self) -> BirdPhotoFramer:
        return BirdPhotoFramer(DATA / "models" / "ssd_mobilenet_v1.tflite")

    def get_featured(self, name: str) -> dict:
        path = self.featured_path(name)
        metadata = path.with_suffix(".json")
        try:
            profile = json.loads(metadata.read_text(encoding="utf-8"))
            if profile and path.is_file():
                return profile
            if not profile and time() - metadata.stat().st_mtime < PARTIAL_CACHE_SECONDS:
                return {}
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            LOGGER.warning("Could not read cached featured photo for %s", name)

        original = self.get(name).get("photo")
        best = None
        if original:
            best = self._frame_candidate(self.photo_path(name).read_bytes(), original)

        if best is None or best[0] < 0.62:
            taxon = SPECIES_ALIASES.get(name, name)
            try:
                for photo in islice(naturalist_photos(taxon), 6):
                    try:
                        fetched = self._download_photo(photo["url"])
                    except requests.RequestException:
                        continue
                    if fetched is None:
                        continue
                    candidate = self._frame_candidate(fetched[0], photo)
                    if candidate and (best is None or candidate[0] > best[0]):
                        best = candidate
                    if best and best[0] >= 0.80:
                        break
            except (requests.RequestException, KeyError, ValueError, OSError):
                LOGGER.warning("Could not look for alternate photographs of %s", name)

        profile = {}
        if best:
            _, image, profile = best
            image.thumbnail((1000, 600), Image.Resampling.LANCZOS)
            pending = path.with_suffix(".download")
            image.save(pending, format="JPEG", quality=90, optimize=True)
            pending.replace(path)
        pending = metadata.with_suffix(".tmp")
        pending.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        pending.replace(metadata)
        return profile

    def _frame_candidate(self, data: bytes, photo: dict) -> tuple[float, Image.Image, dict] | None:
        try:
            with Image.open(io.BytesIO(data)) as source:
                if min(source.size) < 160 or source.width * source.height > 12_000_000:
                    return None
                original = ImageOps.exif_transpose(source).convert("RGB")
        except (OSError, Image.DecompressionBombError):
            return None
        subject = self.framer.subject(original)
        if subject is None:
            return None
        score, box = subject
        image = frame_photo(original, box)
        cropped = image is not original
        # Prefer a composition that fills the frame while keeping the bird in view.
        if abs(image.width / image.height - 5 / 3) > 0.05:
            score *= 0.76
        return score, image, {
            "credit": photo["credit"], "source_url": photo["source_url"], "cropped": cropped,
        }

    def get(self, name: str) -> dict:
        metadata = self.directory / f"{name}.json"
        profile = {}
        if metadata.is_file():
            try:
                profile = json.loads(metadata.read_text(encoding="utf-8"))
                if profile.get("photo") and not self.photo_path(name).is_file():
                    profile["photo"] = None
                if (profile.get("summary") and profile.get("photo")
                        or time() - metadata.stat().st_mtime < PARTIAL_CACHE_SECONDS):
                    return profile
            except (OSError, ValueError):
                LOGGER.warning("Could not read cached species profile: %s", name)

        self._fill_profile(name, profile)
        pending = metadata.with_suffix(".tmp")
        pending.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        pending.replace(metadata)
        return profile

    def _fill_profile(self, name: str, profile: dict):
        taxon = SPECIES_ALIASES.get(name, name)
        photo_title = None
        for lang in ("zh", "en"):
            if profile.get("summary") and (photo_title or profile.get("photo")):
                break
            try:
                page = wikipedia_page(lang, taxon)
                if lang == "en" and not profile.get("summary") and page.get("langlinks"):
                    zh_title = page["langlinks"][0]["title"]
                    zh_page = wikipedia_page("zh", zh_title)
                    if zh_page.get("extract"):
                        photo_title = photo_title or zh_page.get("pageimage")
                        self._set_summary(profile, "zh", zh_page)
                if page.get("extract") and not profile.get("summary"):
                    self._set_summary(profile, lang, page)
                photo_title = photo_title or page.get("pageimage")
            except (requests.RequestException, KeyError, ValueError):
                LOGGER.warning("Could not get %s overview from %s Wikipedia", name, lang)

        if profile.get("photo"):
            return
        for lookup, subject in ((commons_photo, photo_title), (naturalist_photo, taxon)):
            if subject is None:
                continue
            try:
                photo = lookup(subject)
                if photo:
                    mime = self._save_photo(name, photo["url"])
                    if mime:
                        profile["photo"] = {"credit": photo["credit"], "source_url": photo["source_url"],
                                            "mime": mime}
                        break
            except (requests.RequestException, KeyError, ValueError, OSError):
                LOGGER.warning("Could not cache a bird photograph from %s for %s", lookup.__name__, name)

    @staticmethod
    def _set_summary(profile: dict, language: str, page: dict):
        profile["summary"] = " ".join(page["extract"].split())
        profile["summary_language"] = language
        profile["summary_url"] = f"https://{language}.wikipedia.org/wiki/{quote(page['title'].replace(' ', '_'))}"

    @staticmethod
    def _download_photo(url: str) -> tuple[bytes, str] | None:
        address = urlsplit(url)
        if address.scheme != "https" or address.hostname not in IMAGE_HOSTS:
            return None
        with requests.get(url, headers=HEADERS, stream=True, timeout=TIMEOUT) as response:
            response.raise_for_status()
            mime = response.headers.get("Content-Type", "").split(";", 1)[0]
            if mime not in PHOTO_TYPES:
                return None
            data = bytearray()
            for chunk in response.iter_content(64 * 1024):
                if len(data) + len(chunk) > MAX_PHOTO_BYTES:
                    return None
                data.extend(chunk)
        if not data:
            return None
        return bytes(data), mime

    def _save_photo(self, name: str, url: str) -> str | None:
        fetched = self._download_photo(url)
        if fetched is None:
            return None
        data, mime = fetched
        path = self.photo_path(name)
        pending = path.with_suffix(".download")
        pending.write_bytes(data)
        pending.replace(path)
        return mime
