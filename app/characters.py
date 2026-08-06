import json
import re
import shutil
import uuid
from pathlib import Path

from app import config


class CharacterError(Exception):
    pass


_EXT_BY_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
_MIME_BY_EXT = {v: k for k, v in _EXT_BY_MIME.items()}


def _char_dir(character_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", character_id):
        raise CharacterError("Некорректный id персонажа")
    d = config.CHARACTERS_DIR / character_id
    if not (d / "meta.json").exists():
        raise CharacterError("Персонаж не найден")
    return d


def _photo_files(d: Path) -> list[Path]:
    return sorted(p for p in d.iterdir() if p.suffix in _MIME_BY_EXT)


def create_character(name: str, photos: list[tuple[bytes, str]]) -> dict:
    character_id = uuid.uuid4().hex[:12]
    d = config.CHARACTERS_DIR / character_id
    d.mkdir(parents=True)
    for i, (data, mime) in enumerate(photos, 1):
        (d / f"{i}{_EXT_BY_MIME[mime]}").write_bytes(data)
    (d / "meta.json").write_text(
        json.dumps({"name": name}, ensure_ascii=False), encoding="utf-8"
    )
    return {"id": character_id, "name": name, "photos": len(photos)}


def list_characters() -> list[dict]:
    if not config.CHARACTERS_DIR.exists():
        return []
    result = []
    for d in sorted(config.CHARACTERS_DIR.iterdir()):
        meta = d / "meta.json"
        if not d.is_dir() or not meta.exists():
            continue
        name = json.loads(meta.read_text(encoding="utf-8"))["name"]
        result.append({"id": d.name, "name": name, "photos": len(_photo_files(d))})
    return result


def load_photos(character_id: str) -> list[tuple[bytes, str]]:
    files = _photo_files(_char_dir(character_id))
    if not files:
        raise CharacterError("У персонажа нет фотографий")
    return [(p.read_bytes(), _MIME_BY_EXT[p.suffix]) for p in files]


def load_reference_photos(
    character_ids: list[str], limit: int | None = None
) -> list[tuple[bytes, str]]:
    """Собирает референсы нескольких персонажей: фото сгруппированы по
    персонажам (важно для промпта «первый референс — X, второй — Y»),
    квота на персонажа делится поровну, всего не больше `limit`."""
    limit = limit or config.MAX_REFERENCE_PHOTOS
    ids = list(dict.fromkeys(character_ids))
    if len(ids) > config.MAX_CHARACTERS_PER_VIDEO:
        raise CharacterError(
            f"Не больше {config.MAX_CHARACTERS_PER_VIDEO} персонажей на одно видео")
    photo_sets = [load_photos(cid) for cid in ids]
    per_character = max(1, limit // len(photo_sets))
    result = []
    for photos in photo_sets:
        result.extend(photos[:per_character])
    return result[:limit]


def photo_path(character_id: str, index: int) -> tuple[Path, str]:
    files = _photo_files(_char_dir(character_id))
    if not 0 <= index < len(files):
        raise CharacterError("Нет такой фотографии")
    p = files[index]
    return p, _MIME_BY_EXT[p.suffix]


def delete_character(character_id: str) -> None:
    shutil.rmtree(_char_dir(character_id))
