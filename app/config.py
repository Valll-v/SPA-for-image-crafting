import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


APP_TITLE = os.getenv("APP_TITLE", "AI-студия")

# ───────── Доступ к API ─────────
API_KEY = os.getenv("AITUNNEL_API_KEY", "")
BASE_URL = os.getenv("AITUNNEL_BASE_URL", "https://api.aitunnel.ru/v1/")

# ───────── Модели ─────────
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "flux.2-max")
IMAGE_SIZE = os.getenv("IMAGE_SIZE", "1024x1024")

VIDEO_MODEL = os.getenv("VIDEO_MODEL", "wan-2.7")
VIDEO_SIZE = os.getenv("VIDEO_SIZE", "1280x720")
VIDEO_DURATION = _int("VIDEO_DURATION", 5)
REFERENCE_VIDEO_MODEL = os.getenv("REFERENCE_VIDEO_MODEL") or VIDEO_MODEL
VIDEO_EDIT_MODEL = os.getenv("VIDEO_EDIT_MODEL", "aleph-2")
VIDEO_EDIT_REF_MODEL = os.getenv("VIDEO_EDIT_REF_MODEL", "hailuo-3")

PROMPT_MODEL = os.getenv("PROMPT_MODEL", "grok-4.5")
VOICE_MODEL = os.getenv("VOICE_MODEL", "gemini-2.5-flash")
CHAT_MODEL = os.getenv("CHAT_MODEL", "grok-4.5")
CHAT_HISTORY = _int("CHAT_HISTORY", 10)

# ───────── Сервер ─────────
HOST = os.getenv("HOST", "127.0.0.1")
PORT = _int("PORT", 8000)
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")

DATA_DIR = ROOT / "data"
CHARACTERS_DIR = DATA_DIR / "characters"
UPLOADS_DIR = DATA_DIR / "uploads"
HISTORY_FILE = DATA_DIR / "videos.json"
VIDEO_CACHE_DIR = Path(os.getenv("VIDEO_CACHE_DIR", "")) if os.getenv(
    "VIDEO_CACHE_DIR"
) else DATA_DIR / "cache"

# ───────── Лимиты ─────────
MAX_IMAGE_BYTES = _int("MAX_IMAGE_MB", 10) * 1024 * 1024
MAX_VIDEO_BYTES = _int("MAX_VIDEO_MB", 30) * 1024 * 1024
MAX_AUDIO_BYTES = _int("MAX_AUDIO_MB", 20) * 1024 * 1024
MAX_CHARACTER_PHOTOS = _int("MAX_CHARACTER_PHOTOS", 5)
MAX_CHARACTERS_PER_VIDEO = _int("MAX_CHARACTERS_PER_VIDEO", 3)
MAX_REFERENCE_PHOTOS = _int("MAX_REFERENCE_PHOTOS", 6)
MIN_VIDEO_FRAMES = _int("MIN_VIDEO_FRAMES", 4)
MAX_VIDEO_FRAMES = _int("MAX_VIDEO_FRAMES", 10)
MAX_PROMPT_IMAGES = _int("MAX_PROMPT_IMAGES", 4)

ALLOWED_MIME = {"image/png", "image/jpeg", "image/webp"}
ALLOWED_VIDEO_MIME = {"video/mp4", "video/webm", "video/quicktime"}

# ───────── Правила составления промптов ─────────
PROMPT_PEOPLE_RULE = os.getenv("PROMPT_PEOPLE_RULE", "").strip()
PROMPT_ENVIRONMENT = os.getenv("PROMPT_ENVIRONMENT", "simple").strip().lower()


def public_settings() -> dict:
    """Настройки, которые нужны фронтенду (без ключей и путей)."""
    return {
        "title": APP_TITLE,
        "maxImageMb": MAX_IMAGE_BYTES // (1024 * 1024),
        "maxVideoMb": MAX_VIDEO_BYTES // (1024 * 1024),
        "maxAudioMb": MAX_AUDIO_BYTES // (1024 * 1024),
        "maxCharacterPhotos": MAX_CHARACTER_PHOTOS,
        "maxCharactersPerVideo": MAX_CHARACTERS_PER_VIDEO,
        "maxPromptImages": MAX_PROMPT_IMAGES,
        "chatHistory": CHAT_HISTORY,
        "videoDuration": VIDEO_DURATION,
        "models": {
            "image": IMAGE_MODEL,
            "video": VIDEO_MODEL,
            "reference": REFERENCE_VIDEO_MODEL,
            "videoEdit": VIDEO_EDIT_MODEL,
            "videoEditRef": VIDEO_EDIT_REF_MODEL,
            "prompt": PROMPT_MODEL,
            "voice": VOICE_MODEL,
            "chat": CHAT_MODEL,
        },
        "hasPublicUrl": bool(PUBLIC_BASE_URL),
    }
