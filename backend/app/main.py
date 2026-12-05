import asyncio
import logging
from collections import OrderedDict, defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, HTTPException, Path, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .analyzer import MAX_BYTES, BirdAnalyzer, decode_wav, signal_summary
from .config import DATA, RECORDINGS, STATIC, Settings
from .models import Clip
from .species import SpeciesProfiles
from .storage import Recordings

LOGGER = logging.getLogger(__name__)
HARDWARE_TIMEOUT = timedelta(seconds=20)
UPLOAD_RECEIPT_LIMIT = 128
CANDIDATE_MIN_CONF = 0.15
WAV_TYPES = {"audio/wav", "audio/wave", "audio/x-wav"}
SpeciesName = Annotated[str, Path(max_length=72, pattern=r"^[A-Z][a-z-]+(?: [a-z-]+){1,2}$")]


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()
    app.state.analyzer = await run_in_threadpool(BirdAnalyzer, settings, DATA / "bird_names_cn.json")
    app.state.recordings = Recordings(RECORDINGS, app.state.analyzer.names)
    app.state.species = SpeciesProfiles(DATA / "species_cache")
    app.state.species_locks = defaultdict(asyncio.Lock)
    app.state.species_slots = asyncio.Semaphore(3)
    app.state.settings = settings
    app.state.lock = asyncio.Lock()
    app.state.upload_receipts = OrderedDict()
    app.state.last_clip = None
    app.state.last_outcome = None
    app.state.last_candidate = None
    app.state.hardware_seen = None
    app.state.hardware_id = None
    yield


app = FastAPI(title="BioAcousticNet", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
async def dashboard():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
async def status():
    state = app.state
    now = datetime.now(timezone.utc)
    seen = state.hardware_seen
    return {
        "device_online": seen is not None and now - seen < HARDWARE_TIMEOUT,
        "device_id": state.hardware_id,
        "hardware_seen": seen,
        "processing": state.lock.locked(),
        "last_clip": state.last_clip,
        "last_outcome": state.last_outcome,
        "last_candidate": state.last_candidate,
        "min_conf": state.settings.min_conf,
        "history": state.recordings.recent,
    }


@app.post("/api/upload")
async def upload(
    request: Request,
    device_id: Annotated[str | None, Header(alias="X-Device-Id", min_length=1, max_length=48)] = None,
    test_source: Annotated[str | None, Header(alias="X-Test-Source")] = None,
    clip_id: Annotated[UUID | None, Header(alias="X-Clip-Id")] = None,
):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in WAV_TYPES:
        raise HTTPException(415, "请以 audio/wav 上传。")

    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "WAV 体积超过 6 MiB。")
        payload.extend(chunk)

    body = bytes(payload)
    try:
        samples, rate = decode_wav(body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    state = app.state
    peak, waveform = signal_summary(samples)
    clip = Clip(
        received_at=datetime.now(timezone.utc),
        device=device_id or ("网页联调" if test_source == "browser" else "WAV 联调"),
        duration=len(samples) / rate,
        sample_rate=rate,
        peak_dbfs=peak,
        waveform=waveform,
    )
    if device_id and not test_source:
        state.hardware_seen = clip.received_at
        state.hardware_id = device_id

    recording_id = clip_id.hex if clip_id else uuid4().hex
    async with state.lock:
        if clip_id is not None:
            body_hash = sha256(body).digest()
            receipt = state.upload_receipts.get(recording_id)
            if receipt is not None:
                previous_hash, previous_clip, previous_detection = receipt
                if body_hash != previous_hash or clip.device != previous_clip.device:
                    raise HTTPException(409, "该片段 ID 已用于不同的上传。")
                return {"recording_id": recording_id, "clip": previous_clip, "detection": previous_detection}

            # Successful detections remain idempotent after the service restarts.
            saved = await run_in_threadpool(state.recordings.find, recording_id)
            if saved is not None:
                previous_body = await run_in_threadpool(state.recordings.audio_path(recording_id).read_bytes)
                if body != previous_body or clip.device != saved.clip.device:
                    raise HTTPException(409, "该片段 ID 已用于不同的上传。")
                return {"recording_id": recording_id, "clip": saved.clip, "detection": saved}

        try:
            original = await run_in_threadpool(state.recordings.archive_original, recording_id, clip, body)
        except (OSError, ValueError) as exc:
            LOGGER.exception("Could not archive original WAV from %s", clip.device)
            state.last_clip = clip
            state.last_candidate = None
            state.last_outcome = "error"
            raise HTTPException(500, "原始录音保存失败，请检查 Mac 的磁盘空间和日志。") from exc
        if original is None:
            raise HTTPException(409, "该片段 ID 已用于不同的上传。")
        clip = original
        state.last_clip = clip
        state.last_outcome = None
        state.last_candidate = None
        try:
            candidate = await run_in_threadpool(
                state.analyzer.identify,
                samples,
                clip,
                min_conf=min(CANDIDATE_MIN_CONF, state.settings.min_conf),
            )
            detection = None
            if candidate is not None and candidate.confidence > state.settings.min_conf:
                detection = await run_in_threadpool(state.recordings.save, clip, candidate, recording_id)
                state.recordings.remember(detection)
        except Exception as exc:
            LOGGER.exception("Could not process audio from %s", clip.device)
            state.last_outcome = "error"
            raise HTTPException(500, "识别或录音保存失败，请查看 Mac 上的服务日志。") from exc

        state.last_outcome = "detected" if detection else "no_match"
        state.last_candidate = candidate if detection is None else None
        if clip_id is not None:
            state.upload_receipts[recording_id] = (body_hash, clip, detection)
            if len(state.upload_receipts) > UPLOAD_RECEIPT_LIMIT:
                state.upload_receipts.popitem(last=False)
        return {"recording_id": recording_id, "clip": clip, "detection": detection}


@app.get("/api/recordings/{recording_id}.wav", include_in_schema=False)
async def recording(recording_id: UUID):
    path = app.state.recordings.audio_path(recording_id.hex)
    if not path.is_file() or not app.state.recordings.detection_path(recording_id.hex).is_file():
        raise HTTPException(404, "找不到这段录音。")
    return FileResponse(path, media_type="audio/wav")


@app.get("/api/species/{name}")
async def species_profile(name: SpeciesName):
    state = app.state
    async with state.species_locks[name], state.species_slots:
        return await run_in_threadpool(state.species.get, name)


@app.get("/api/species/{name}/photo", include_in_schema=False)
async def species_photo(name: SpeciesName):
    profile = await species_profile(name)
    photo = profile.get("photo")
    if not photo:
        raise HTTPException(404, "暂无鸟照。")
    return FileResponse(
        app.state.species.photo_path(name),
        media_type=photo["mime"],
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/species/{name}/featured")
async def featured_species_photo(name: SpeciesName):
    state = app.state
    async with state.species_locks[name], state.species_slots:
        return await run_in_threadpool(state.species.get_featured, name)


@app.get("/api/species/{name}/featured.jpg", include_in_schema=False)
async def featured_species_image(name: SpeciesName):
    path = app.state.species.featured_path(name)
    if not path.is_file():
        raise HTTPException(404, "暂无精选鸟照。")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})
