import base64

import httpx
from openai import OpenAI, APIError

from app import config


class ImageEditError(Exception):
    pass


def _client() -> OpenAI:
    if not config.API_KEY:
        raise ImageEditError("AITUNNEL_API_KEY не задан — заполните .env")
    return OpenAI(api_key=config.API_KEY, base_url=config.BASE_URL)


def edit_image(image_bytes: bytes, filename: str, mime: str, prompt: str) -> bytes:
    """Отправляет картинку и промпт в aitunnel, возвращает PNG-байты результата."""
    try:
        response = _client().images.edit(
            model=config.IMAGE_MODEL,
            image=(filename, image_bytes, mime),
            prompt=prompt,
            n=1,
            size=config.IMAGE_SIZE,
        )
    except APIError as e:
        raise ImageEditError(f"Ошибка API ({e.status_code}): {e.message}") from e

    if not response.data:
        raise ImageEditError("API вернул пустой ответ")

    item = response.data[0]
    if item.b64_json:
        return base64.b64decode(item.b64_json)
    if item.url:
        r = httpx.get(item.url, timeout=60, follow_redirects=True)
        r.raise_for_status()
        return r.content
    raise ImageEditError("В ответе API нет изображения")
