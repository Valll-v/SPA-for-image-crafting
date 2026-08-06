import json
import threading
import time

from app import config, video

FILE = config.HISTORY_FILE
_lock = threading.Lock()

_ACTIVE = {"pending", "in_progress"}


def _load() -> list[dict]:
    if not FILE.exists():
        return []
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def _save(records: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(
        json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def add(job_id: str, prompt: str, source: str, model: str, **extra) -> None:
    with _lock:
        records = _load()
        records.append({
            "id": job_id,
            "prompt": prompt,
            "source": source,
            "model": model,
            "status": "pending",
            "created": int(time.time()),
            **{k: v for k, v in extra.items() if v is not None},
        })
        _save(records)


def update_status(job_id: str, status: str) -> None:
    with _lock:
        records = _load()
        for r in records:
            if r["id"] == job_id and r["status"] != status:
                r["status"] = status
                _save(records)
                break


def list_all(refresh: bool = True) -> list[dict]:
    """Список видео, новые сверху. refresh — дообновить статусы активных
    задач запросами к aitunnel (GET бесплатные, обычно их 0–2)."""
    with _lock:
        records = _load()

    changed = False
    if refresh:
        for r in records:
            if r["status"] in _ACTIVE:
                try:
                    r["status"] = video.job_status(r["id"])["status"]
                    changed = True
                except video.VideoError:
                    pass
    if changed:
        with _lock:
            saved = _load()
            by_id = {r["id"]: r["status"] for r in records}
            for r in saved:
                if r["id"] in by_id:
                    r["status"] = by_id[r["id"]]
            _save(saved)

    return sorted(records, key=lambda r: r["created"], reverse=True)
