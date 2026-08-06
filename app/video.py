import base64
import logging
import re
import tempfile
import threading
from pathlib import Path

import httpx

from app import config

log = logging.getLogger("uvicorn.error")

CACHE_DIR = config.VIDEO_CACHE_DIR
_download_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class VideoError(Exception):
    pass


def _headers() -> dict:
    if not config.API_KEY:
        raise VideoError("AITUNNEL_API_KEY не задан — заполните .env")
    return {"Authorization": f"Bearer {config.API_KEY}"}


def _base() -> str:
    return config.BASE_URL.rstrip("/")


def _data_url(image_bytes: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"


_models_cache: dict | None = None


def _model_info(model: str) -> dict:
    """Метаданные модели из публичного каталога aitunnel (кэш на процесс)."""
    global _models_cache
    if _models_cache is None:
        url = config.BASE_URL.rstrip("/").removesuffix("/v1") \
            + "/public/aitunnel/models/videos"
        try:
            _models_cache = httpx.get(url, timeout=20).json()
        except Exception:
            _models_cache = {}
    return _models_cache.get(model) or {}


def _fit_size(model: str, size: str) -> str:
    """Подгоняет размер под модель: если запрошенный не поддерживается,
    берёт поддерживаемый с ближайшим соотношением сторон и площадью."""
    supported = _model_info(model).get("supported_sizes")
    if not supported or size in supported:
        return size
    w, h = map(int, size.split("x"))

    def score(s: str):
        sw, sh = map(int, s.split("x"))
        return (abs(sw / sh - w / h), abs(sw * sh - w * h))

    best = min(supported, key=score)
    log.info("aitunnel: %s не поддерживает %s, берём %s", model, size, best)
    return best


def supports_seed(model: str) -> bool:
    return bool(_model_info(model).get("supports_seed"))


def _apply_extras(payload: dict, model: str, seed: int | None, negative: str) -> None:
    """seed и negative_prompt добавляются только если модель их принимает
    (negative_prompt уходит passthrough-объектом provider; у veo ключ
    в camelCase)."""
    if seed is not None and supports_seed(model):
        payload["seed"] = seed
    if negative:
        allowed = _model_info(model).get("allowed_passthrough_parameters") or []
        key = next((k for k in ("negative_prompt", "negativePrompt") if k in allowed), None)
        if key:
            payload["provider"] = {key: negative}


def _fit_duration(model: str, duration: int) -> int:
    """Подгоняет длительность под поддерживаемые моделью значения."""
    supported = _model_info(model).get("supported_durations")
    if not supported or duration in supported:
        return duration
    best = min(supported, key=lambda d: abs(d - duration))
    log.info("aitunnel: %s не поддерживает %d с, берём %d с", model, duration, best)
    return best


def _submit(payload: dict) -> str:
    log.info("aitunnel: POST /videos (model=%s)", payload["model"])
    r = httpx.post(f"{_base()}/videos", headers=_headers(), json=payload, timeout=120)
    if r.status_code >= 400:
        raise VideoError(_api_error(r))
    job = r.json()
    if "id" not in job:
        raise VideoError(f"Неожиданный ответ API: {job}")
    log.info("aitunnel: job %s submitted", job["id"])
    return job["id"]


def submit_video(
    image_bytes: bytes, mime: str, prompt: str, duration: int | None = None,
    seed: int | None = None, negative: str = "",
) -> str:
    """Ставит задачу image-to-video (фото — первый кадр), возвращает id."""
    payload = {
        "model": config.VIDEO_MODEL,
        "prompt": prompt,
        "size": _fit_size(config.VIDEO_MODEL, config.VIDEO_SIZE),
        "duration": _fit_duration(config.VIDEO_MODEL, duration or config.VIDEO_DURATION),
        "frame_images": [
            {
                "type": "image_url",
                "image_url": {"url": _data_url(image_bytes, mime)},
                "frame_type": "first_frame",
            }
        ],
    }
    _apply_extras(payload, config.VIDEO_MODEL, seed, negative)
    return _submit(payload)


def submit_video_with_references(
    photos: list[tuple[bytes, str]], prompt: str, duration: int | None = None,
    seed: int | None = None, negative: str = "",
) -> str:
    """Ставит задачу reference-to-video: фото персонажа как референсы."""
    model = config.REFERENCE_VIDEO_MODEL
    payload = {
        "model": model,
        "prompt": prompt,
        "size": _fit_size(model, config.VIDEO_SIZE),
        "duration": _fit_duration(model, duration or config.VIDEO_DURATION),
        "input_references": [
            {"type": "image_url", "image_url": {"url": _data_url(data, mime)}}
            for data, mime in photos
        ],
    }
    _apply_extras(payload, model, seed, negative)
    return _submit(payload)


def job_status(job_id: str) -> dict:
    """Возвращает {'status': ..., 'error': ...} по задаче."""
    r = httpx.get(f"{_base()}/videos/{job_id}", headers=_headers(), timeout=60)
    if r.status_code >= 400:
        raise VideoError(_api_error(r))
    job = r.json()
    return {
        "status": job.get("status", "unknown"),
        "error": job.get("error"),
        "urls": job.get("unsigned_urls") or [],
    }


def submit_video_edit(
    video_url: str,
    photos: list[tuple[bytes, str]],
    prompt: str,
    duration: int | None = None,
    seed: int | None = None,
    negative: str = "",
) -> str:
    """Правка готового видео (video-to-video). Проверено зондами схемы:
    aleph-2 берёт видео data-URL'ом, но не принимает фото-референсы;
    hailuo-3 принимает video+image, но видео — только публичным URL.
    Поэтому: без фото — VIDEO_EDIT_MODEL и любой url, с фото —
    VIDEO_EDIT_REF_MODEL (вызывающий обязан передать публичный video_url).
    size/duration не передаём — модель сохраняет параметры исходника."""
    refs = [{"type": "video_url", "video_url": {"url": video_url}}] + [
        {"type": "image_url", "image_url": {"url": _data_url(data, mime)}}
        for data, mime in photos
    ]
    model = config.VIDEO_EDIT_REF_MODEL if photos else config.VIDEO_EDIT_MODEL
    payload = {
        "model": model,
        "prompt": prompt,
        "input_references": refs,
    }
    if duration:  # без duration модель сохраняет длительность исходника
        payload["duration"] = _fit_duration(model, duration)
    _apply_extras(payload, model, seed, negative)
    return _submit(payload)


def download_video(job_id: str) -> Path:
    """Скачивает готовое видео с aitunnel один раз, дальше отдаёт из кэша.

    Браузерный <video> и кнопка «Скачать» дёргают файл по несколько раз —
    без кэша каждый запрос уходил бы в aitunnel заново.
    """
    if not re.fullmatch(r"[\w-]+", job_id):
        raise VideoError("Некорректный id задачи")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{job_id}.mp4"

    with _locks_guard:
        lock = _download_locks.setdefault(job_id, threading.Lock())
    with lock:
        if path.exists() and path.stat().st_size > 0:
            return path

        status = job_status(job_id)
        if status["status"] != "completed" or not status["urls"]:
            raise VideoError("Видео ещё не готово")

        log.info("aitunnel: downloading video for job %s", job_id)
        tmp = path.with_suffix(".part")
        with httpx.stream(
            "GET", status["urls"][0], headers=_headers(), timeout=300,
            follow_redirects=True,
        ) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
        tmp.rename(path)
        log.info("aitunnel: job %s cached, %d bytes", job_id, path.stat().st_size)
        return path


def _api_error(r: httpx.Response) -> str:
    try:
        err = r.json().get("error")
        msg = err.get("message") if isinstance(err, dict) else err
    except Exception:
        msg = r.text[:300]
    return f"Ошибка API ({r.status_code}): {msg}"
