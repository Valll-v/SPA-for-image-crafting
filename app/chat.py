import logging
from collections.abc import Iterator

from openai import OpenAI, APIError

from app import config

MAX_CHARS = 4000
MAX_HISTORY = 40  # жёсткий потолок глубины
TIMEOUT = 600  # reasoning-модели думают долго

log = logging.getLogger("uvicorn.error")


class ChatError(Exception):
    pass


def _client() -> OpenAI:
    if not config.API_KEY:
        raise ChatError("AITUNNEL_API_KEY не задан — заполните .env")
    return OpenAI(api_key=config.API_KEY, base_url=config.BASE_URL, timeout=TIMEOUT)


def _payload(
    messages: list[dict],
    system: str,
    attachments: list[dict] | None,
    limit: int | None = None,
) -> list[dict]:
    """Сообщения для API.

    `system` задаёт характер собеседника и приходит с фронтенда — сервер
    его не сочиняет и не правит. `attachments` — готовые content-части
    (картинки, кадры видео), прикладываются к последнему сообщению
    пользователя, чтобы не таскать медиа через всю историю.
    """
    depth = max(2, min(MAX_HISTORY, limit or config.CHAT_HISTORY))
    history: list[dict] = []
    for m in messages[-depth:]:
        role = m.get("role")
        content = (m.get("content") or "").strip()[:MAX_CHARS]
        if role in ("user", "assistant") and content:
            history.append({"role": role, "content": content})
    if not history and not attachments:
        raise ChatError("Пустое сообщение")

    if attachments:
        if not history or history[-1]["role"] != "user":
            history.append({"role": "user", "content": "Посмотри вложение."})
        last = history[-1]
        last["content"] = [{"type": "text", "text": last["content"]}] + attachments

    return ([{"role": "system", "content": system.strip()[:MAX_CHARS]}]
            if system.strip() else []) + history


def validate(
    messages: list[dict], system: str = "", attachments: list[dict] | None = None,
    limit: int | None = None,
) -> None:
    """Проверяет вход до старта потока — иначе ошибка ушла бы внутрь тела
    ответа, где фронтенд уже не увидит HTTP-код."""
    _client()
    _payload(messages, system, attachments, limit)


def stream_reply(
    messages: list[dict], system: str = "", attachments: list[dict] | None = None,
    limit: int | None = None,
) -> Iterator[str]:
    """Ответ модели по мере генерации.

    Потоком, потому что reasoning-модели молчат десятки секунд, и обычный
    запрос успевает оборваться на стороне браузера ещё до ответа.
    """
    payload = _payload(messages, system, attachments, limit)
    log.info("chat: %d сообщений в запросе (глубина %s)",
             len(payload), limit or config.CHAT_HISTORY)
    try:
        stream = _client().chat.completions.create(
            model=config.CHAT_MODEL,
            messages=payload,
            max_tokens=1500,
            stream=True,
        )
        got = False
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta.content
            if delta:
                got = True
                yield delta
        if not got:
            yield "[модель вернула пустой ответ]"
    except APIError as e:
        log.info("chat: ошибка API %s: %s", e.status_code, e.message)
        yield f"\n[ошибка API ({e.status_code}): {e.message}]"
    except Exception as e:  # noqa: BLE001 — текст ошибки нужен пользователю
        log.exception("chat: сбой потока")
        yield f"\n[сбой: {e}]"


def reply(
    messages: list[dict], system: str = "", attachments: list[dict] | None = None
) -> str:
    """Ответ целиком (используется, если поток не нужен)."""
    payload = _payload(messages, system, attachments)
    try:
        resp = _client().chat.completions.create(
            model=config.CHAT_MODEL, messages=payload, max_tokens=1500,
        )
    except APIError as e:
        raise ChatError(f"Ошибка API ({e.status_code}): {e.message}") from e

    result = (resp.choices[0].message.content or "").strip()
    if not result:
        raise ChatError("Модель вернула пустой ответ")
    return result
