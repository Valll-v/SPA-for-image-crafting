import base64
import logging
import subprocess
import tempfile
from pathlib import Path

from openai import OpenAI, APIError

from app import config, pitch

log = logging.getLogger("uvicorn.error")


class PromptError(Exception):
    pass


_BASE = (
    "Ты — помощник по составлению промптов для генерации изображений и видео. "
    "По описанию пользователя и приложенным референсам (картинки, кадры из "
    "видео) составь ОДИН детальный промпт по структуре: субъект(ы); одно "
    "конкретное действие (без последовательности событий); окружение; "
    "камера (план, движение); стиль и темп. "
)

# Окружение: подробное описание обстановки перетягивает внимание модели
# с людей и действия, поэтому по умолчанию сворачиваем его до одной фразы.
_ENVIRONMENT = {
    "simple": (
        "ВАЖНО про окружение: одна короткая нейтральная фраза (например "
        "«обычная комната, ровный тёплый свет» или «однотонный светлый фон»). "
        "НЕ перечисляй предметы обстановки, детали интерьера, текстуры, погоду "
        "и сложные схемы освещения. Основной объём промпта отдавай субъектам, "
        "их действию и камере. "
    ),
    "detailed": (
        "Окружение и свет опиши выразительно: место, время суток, характер "
        "освещения и атмосферу. "
    ),
}

# Внешность людей обычно задаётся референс-фото, а не текстом: конфликт
# описания с фото ухудшает сходство. Правило настраивается под свой сценарий
# через PROMPT_PEOPLE_RULE.
_PEOPLE_DEFAULT = (
    "ВАЖНО про людей: их внешность задаётся референс-фотографиями на стороне "
    "генератора, поэтому НЕ описывай лица, причёски и телосложение — упоминай "
    "людей кратко («человек с референсного фото») и описывай только позу, "
    "действие и расположение в кадре. Одежду упоминай, только если "
    "пользователь попросил конкретную. "
)

_TAIL = (
    "Если приложена раскадровка видео — кадры идут по порядку времени: "
    "определи по ним, что меняется от кадра к кадру (движение людей, "
    "движение и план камеры, темп), и отрази эту динамику в промпте одним "
    "непрерывным действием. Пиши на языке описания пользователя (по "
    "умолчанию по-русски). "
    "Если дано описание звучания голоса — включи его в промпт короткой "
    "фразой в конце (голос: …), не пересказывая содержание речи. "
    "В ответе верни только текст промпта, без пояснений и кавычек."
)


def system_prompt() -> str:
    """Инструкция для LLM; правила про окружение и людей — из настроек."""
    people = config.PROMPT_PEOPLE_RULE
    return (
        _BASE
        + _ENVIRONMENT.get(config.PROMPT_ENVIRONMENT, _ENVIRONMENT["simple"])
        + (f"ВАЖНО про людей: {people} " if people else _PEOPLE_DEFAULT)
        + _TAIL
    )


def shrink_image(data: bytes, mime: str, max_side: int = 1024) -> tuple[bytes, str]:
    """Ужимает картинку до max_side по длинной стороне (JPEG).

    Фото с телефона — 5–15 МБ; в base64 они раздувают запрос к LLM в разы,
    из-за чего он либо отвергается по размеру, либо тянется минутами и
    браузер рвёт соединение. Для описания сцены такого разрешения хватает.
    """
    with tempfile.TemporaryDirectory(prefix="shrink-") as tmp:
        src = Path(tmp) / "src"
        src.write_bytes(data)
        out = Path(tmp) / "out.jpg"
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", str(src),
             "-vf", f"scale='min({max_side},iw)':'min({max_side},ih)'"
                    ":force_original_aspect_ratio=decrease",
             "-q:v", "4", str(out)],
            capture_output=True, timeout=60,
        )
        if proc.returncode != 0 or not out.exists():
            return data, mime  # не смогли — отправим как есть
        return out.read_bytes(), "image/jpeg"





def extract_frames(video_bytes: bytes) -> tuple[list[tuple[float, bytes]], float]:
    """Раскадровка: кадры с таймкодами, равномерно по ролику.

    Число кадров — примерно один в секунду, в пределах настроек,
    чтобы LLM видел развитие сцены, а запрос не раздувался.
    Возвращает [(секунда, jpeg)] и длительность ролика.
    """
    with tempfile.TemporaryDirectory(prefix="prompter-") as tmp:
        src = Path(tmp) / "src"
        src.write_bytes(video_bytes)
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(src)],
            capture_output=True, text=True, timeout=60,
        )
        try:
            duration = float(probe.stdout.strip())
        except ValueError:
            raise PromptError("Не удалось прочитать видео")

        n = max(config.MIN_VIDEO_FRAMES, min(config.MAX_VIDEO_FRAMES, round(duration)))
        frames = []
        for i in range(n):
            ts = duration * (i + 0.5) / n
            out = Path(tmp) / f"f{i}.jpg"
            subprocess.run(
                ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", str(src),
                 "-frames:v", "1",
                 "-vf", "scale='min(768,iw)':-2",
                 "-q:v", "4", str(out)],
                capture_output=True, timeout=60,
            )
            if out.exists():
                frames.append((ts, out.read_bytes()))
        if not frames:
            raise PromptError("Не удалось достать кадры из видео")
        return frames, duration


VOICE_SYSTEM = (
    "Ты — звукорежиссёр. Прослушай запись и опиши ЗВУЧАНИЕ голоса одной "
    "фразой для промпта генератора видео: пол, примерный возраст, тембр "
    "(например хриплый, бархатный, звонкий, с придыханием), темп речи, "
    "манера и эмоция, язык и акцент. "
    "Высота голоса измерена приборно и передана тебе отдельной строкой — "
    "используй ЭТИ цифры дословно и не заменяй их словами «средняя высота». "
    "Содержание сказанного НЕ пересказывай. Ответь только описанием."
)

MAX_VOICE_SECONDS = 30


def describe_voice(audio_bytes: bytes) -> str:
    """Описывает звучание голоса (тембр, высота, темп) по образцу записи.

    Аудио перегоняется в моно-mp3 и обрезается до MAX_VOICE_SECONDS —
    этого хватает для характеристики голоса, а запрос остаётся лёгким.
    """
    if not config.API_KEY:
        raise PromptError("AITUNNEL_API_KEY не задан — заполните .env")

    with tempfile.TemporaryDirectory(prefix="voice-") as tmp:
        src = Path(tmp) / "src"
        src.write_bytes(audio_bytes)
        out = Path(tmp) / "voice.mp3"
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-t", str(MAX_VOICE_SECONDS),
             "-ac", "1", "-ar", "16000", "-b:a", "64k", str(out)],
            capture_output=True, timeout=120,
        )
        if proc.returncode != 0 or not out.exists():
            raise PromptError("Не удалось прочитать аудио — попробуйте MP3 или WAV")
        mp3 = out.read_bytes()

    try:
        measured = pitch.describe(audio_bytes)
    except Exception as e:  # измерение необязательно, описание всё равно будет
        log.info("pitch: высота не измерена (%s)", e)
        measured = ""

    client = OpenAI(api_key=config.API_KEY, base_url=config.BASE_URL)
    try:
        resp = client.chat.completions.create(
            model=config.VOICE_MODEL,
            messages=[
                {"role": "system", "content": VOICE_SYSTEM},
                {"role": "user", "content": [
                    {"type": "text", "text": (
                        "Опиши звучание этого голоса."
                        + (f"\nИзмеренная высота: {measured}." if measured else "")
                    )},
                    {"type": "input_audio", "input_audio": {
                        "data": base64.b64encode(mp3).decode(),
                        "format": "mp3",
                    }},
                ]},
            ],
            max_tokens=300,
        )
    except APIError as e:
        raise PromptError(
            f"Модель {config.VOICE_MODEL} не смогла разобрать аудио "
            f"({e.status_code}): {e.message}"
        ) from e

    result = (resp.choices[0].message.content or "").strip()
    if not result:
        raise PromptError("Модель не описала голос")
    if measured and "Гц" not in result:  # модель проигнорировала цифры — вернём их
        result = f"{result.rstrip('.')}; {measured}"
    return result


def media_parts(
    images: list[tuple[bytes, str]], video_bytes: bytes | None
) -> list[dict]:
    """Картинки и раскадровка видео как content-части для chat.completions."""
    parts: list[dict] = []
    for data, mime in images[:config.MAX_PROMPT_IMAGES]:
        small, small_mime = shrink_image(data, mime)
        parts.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{small_mime};base64,{base64.b64encode(small).decode()}"
            },
        })
    if video_bytes:
        frames, duration = extract_frames(video_bytes)
        parts.append({"type": "text", "text": (
            f"Раскадровка видео: {len(frames)} кадров подряд, длительность "
            f"{duration:.1f} с. Кадры идут по порядку времени."
        )})
        for i, (ts, frame) in enumerate(frames, 1):
            parts.append({
                "type": "text",
                "text": f"Кадр {i} из {len(frames)} — {ts:.1f} с:",
            })
            parts.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{base64.b64encode(frame).decode()}"
                },
            })
    return parts


def build_prompt(
    text: str,
    images: list[tuple[bytes, str]],
    video_bytes: bytes | None,
    voice: str = "",
) -> str:
    if not config.API_KEY:
        raise PromptError("AITUNNEL_API_KEY не задан — заполните .env")

    content: list[dict] = []
    if text:
        content.append({"type": "text", "text": text})
    for data, mime in images[:config.MAX_PROMPT_IMAGES]:
        small, small_mime = shrink_image(data, mime)
        content.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{small_mime};base64,{base64.b64encode(small).decode()}"
            },
        })
    if video_bytes:
        frames, duration = extract_frames(video_bytes)
        content.append({"type": "text", "text": (
            f"Ниже — раскадровка референс-видео: {len(frames)} кадров подряд, "
            f"длительность ролика {duration:.1f} с. Кадры идут по порядку "
            "времени — читай их как последовательность и определи по ней "
            "движение в сцене и движение камеры."
        )})
        for i, (ts, frame) in enumerate(frames, 1):
            content.append({
                "type": "text",
                "text": f"Кадр {i} из {len(frames)} — {ts:.1f} с:",
            })
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(frame).decode()}"},
            })
    if voice:
        content.append({"type": "text", "text": (
            "Звучание голоса персонажа (добавь его в промпт отдельной фразой, "
            f"чтобы генератор озвучил сцену похожим голосом): {voice}"
        )})
    if not content:
        raise PromptError("Дайте описание, картинку или видео")

    client = OpenAI(api_key=config.API_KEY, base_url=config.BASE_URL)
    try:
        resp = client.chat.completions.create(
            model=config.PROMPT_MODEL,
            messages=[
                {"role": "system", "content": system_prompt()},
                {"role": "user", "content": content},
            ],
            max_tokens=1000,
        )
    except APIError as e:
        raise PromptError(f"Ошибка API ({e.status_code}): {e.message}") from e

    result = (resp.choices[0].message.content or "").strip()
    if not result:
        raise PromptError("Модель вернула пустой ответ")
    return result
