import base64
import json
import random
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import chat, characters, config, history, prompter, video
from app.characters import CharacterError
from app.llm import ImageEditError, edit_image

app = FastAPI(title="Image Edit")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


async def _read_upload(image: UploadFile) -> bytes:
    if image.content_type not in config.ALLOWED_MIME:
        raise HTTPException(400, "Поддерживаются только PNG, JPEG и WebP")
    data = await image.read()
    if len(data) > config.MAX_IMAGE_BYTES:
        raise HTTPException(400, "Файл больше 10 МБ")
    if not data:
        raise HTTPException(400, "Пустой файл")
    return data


@app.post("/api/edit")
async def api_edit(image: UploadFile = File(...), prompt: str = Form(...)):
    prompt = prompt.strip()
    if not prompt:
        raise HTTPException(400, "Промпт не может быть пустым")
    data = await _read_upload(image)

    try:
        result = await run_in_threadpool(
            edit_image, data, image.filename or "image.png", image.content_type, prompt
        )
    except ImageEditError as e:
        raise HTTPException(502, str(e)) from e

    return {"image": base64.b64encode(result).decode(), "mime": "image/png"}


async def _read_video_upload(upload: UploadFile) -> bytes:
    if upload.content_type not in config.ALLOWED_VIDEO_MIME:
        raise HTTPException(400, "Поддерживаются видео MP4, WebM и MOV")
    data = await upload.read()
    if len(data) > config.MAX_VIDEO_BYTES:
        raise HTTPException(400, "Видео больше 30 МБ")
    if not data:
        raise HTTPException(400, "Пустой файл")
    return data


@app.post("/api/video")
async def api_video_submit(
    prompt: str = Form(...),
    image: UploadFile | None = File(None),
    source_video: UploadFile | None = File(None),
    character_id: list[str] = Form([]),
    duration: int | None = Form(None),
    seed: int | None = Form(None),
    negative_prompt: str = Form(""),
):
    prompt = prompt.strip()
    negative_prompt = negative_prompt.strip()
    if not prompt:
        raise HTTPException(400, "Промпт не может быть пустым")
    if duration is not None and not 2 <= duration <= 15:
        raise HTTPException(400, "Длительность — от 2 до 15 секунд")

    def pick_seed(model: str) -> int | None:
        if seed is not None:
            return seed
        return random.randint(1, 2**31 - 1) if video.supports_seed(model) else None

    try:
        if source_video is not None and source_video.filename:
            vdata = await _read_video_upload(source_video)
            photos = (
                characters.load_reference_photos(
                    character_id, limit=config.MAX_REFERENCE_PHOTOS // 2)
                if character_id else []
            )
            if photos:
                # hailuo-3 скачивает видео сам — нужен публичный URL
                if not config.PUBLIC_BASE_URL:
                    raise HTTPException(400, (
                        "Замена с фото персонажа требует публичного адреса "
                        "сайта: модель скачивает видео по URL. Задайте "
                        "PUBLIC_BASE_URL в .env (локально — туннель "
                        "cloudflared/ngrok) или уберите персонажей — тогда "
                        "правка пойдёт промптом через "
                        f"{config.VIDEO_EDIT_MODEL}."
                    ))
                ext = {"video/mp4": ".mp4", "video/webm": ".webm",
                       "video/quicktime": ".mov"}[source_video.content_type]
                fname = uuid.uuid4().hex + ext
                config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
                (config.UPLOADS_DIR / fname).write_bytes(vdata)
                video_url = f"{config.PUBLIC_BASE_URL}/files/{fname}"
                model = config.VIDEO_EDIT_REF_MODEL
            else:
                mime = source_video.content_type
                video_url = f"data:{mime};base64,{base64.b64encode(vdata).decode()}"
                model = config.VIDEO_EDIT_MODEL
            used_seed = pick_seed(model)
            job_id = await run_in_threadpool(
                video.submit_video_edit, video_url, photos, prompt, duration,
                used_seed, negative_prompt,
            )
            names = [
                c["name"] for c in characters.list_characters()
                if c["id"] in character_id
            ]
            source = "Правка видео" + (
                " + " + ", ".join(names) if names else ""
            )
            kind = "edit"
        elif character_id:
            photos = characters.load_reference_photos(character_id)
            model = config.REFERENCE_VIDEO_MODEL
            used_seed = pick_seed(model)
            job_id = await run_in_threadpool(
                video.submit_video_with_references, photos, prompt, duration,
                used_seed, negative_prompt,
            )
            names = [
                c["name"] for c in characters.list_characters()
                if c["id"] in character_id
            ]
            source, kind = "Персонажи: " + ", ".join(names), "chars"
        elif image is not None and image.filename:
            data = await _read_upload(image)
            model = config.VIDEO_MODEL
            used_seed = pick_seed(model)
            job_id = await run_in_threadpool(
                video.submit_video, data, image.content_type, prompt, duration,
                used_seed, negative_prompt,
            )
            source, kind = "Фото", "photo"
        else:
            raise HTTPException(400, "Загрузите фото или выберите персонажа")
    except CharacterError as e:
        raise HTTPException(400, str(e)) from e
    except video.VideoError as e:
        raise HTTPException(502, str(e)) from e
    history.add(
        job_id, prompt, source, model,
        kind=kind, seed=used_seed, duration=duration,
        character_ids=character_id or None, negative_prompt=negative_prompt or None,
    )
    return {"id": job_id, "seed": used_seed}


@app.get("/api/videos")
async def api_videos_list():
    return await run_in_threadpool(history.list_all)


@app.post("/api/characters")
async def api_characters_create(
    name: str = Form(...), photos: list[UploadFile] = File(...)
):
    name = name.strip()
    if not name:
        raise HTTPException(400, "Введите имя персонажа")
    if not 1 <= len(photos) <= config.MAX_CHARACTER_PHOTOS:
        raise HTTPException(
            400, f"Нужно от 1 до {config.MAX_CHARACTER_PHOTOS} фотографий"
        )
    items = [(await _read_upload(p), p.content_type) for p in photos]
    return characters.create_character(name, items)


@app.get("/api/characters")
async def api_characters_list():
    return characters.list_characters()


@app.get("/api/characters/{character_id}/photo/{index}")
async def api_character_photo(character_id: str, index: int):
    try:
        path, mime = characters.photo_path(character_id, index)
    except CharacterError as e:
        raise HTTPException(404, str(e)) from e
    return FileResponse(path, media_type=mime)


@app.delete("/api/characters/{character_id}")
async def api_character_delete(character_id: str):
    try:
        characters.delete_character(character_id)
    except CharacterError as e:
        raise HTTPException(404, str(e)) from e
    return {"ok": True}


@app.get("/api/video/{job_id}")
async def api_video_status(job_id: str):
    try:
        status = await run_in_threadpool(video.job_status, job_id)
    except video.VideoError as e:
        raise HTTPException(502, str(e)) from e
    history.update_status(job_id, status["status"])
    return {"status": status["status"], "error": status["error"]}


@app.get("/api/video/{job_id}/file")
async def api_video_file(job_id: str):
    try:
        path = await run_in_threadpool(video.download_video, job_id)
    except video.VideoError as e:
        raise HTTPException(502, str(e)) from e
    return FileResponse(path, media_type="video/mp4", filename="generated.mp4",
                        content_disposition_type="inline")


@app.post("/api/chat")
async def api_chat(
    messages: str = Form("[]"),
    system: str = Form(""),
    images: list[UploadFile] = File([]),
    video_ref: UploadFile | None = File(None),
    history_limit: int | None = Form(None),
):
    try:
        history = json.loads(messages)
        if not isinstance(history, list):
            raise ValueError
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(400, "Некорректная история диалога")

    image_items = []
    for img in images[:config.MAX_PROMPT_IMAGES]:
        if not img.filename:
            continue
        if img.content_type not in config.ALLOWED_MIME:
            raise HTTPException(400, f"«{img.filename}»: нужен PNG, JPEG или WebP")
        data = await img.read()
        if len(data) > config.MAX_IMAGE_BYTES * 3:  # ужимаем сами, можно крупнее
            raise HTTPException(400, f"«{img.filename}» слишком большой")
        if data:
            image_items.append((data, img.content_type))

    video_bytes = None
    if video_ref is not None and video_ref.filename:
        video_bytes = await _read_video_upload(video_ref)

    try:
        parts = await run_in_threadpool(
            prompter.media_parts, image_items, video_bytes
        ) if (image_items or video_bytes) else []
        chat.validate(history, system, parts, history_limit)
    except prompter.PromptError as e:
        raise HTTPException(400, str(e)) from e
    except chat.ChatError as e:
        raise HTTPException(400, str(e)) from e

    return StreamingResponse(
        chat.stream_reply(history, system, parts, history_limit),
        media_type="text/plain; charset=utf-8",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@app.post("/api/prompt")
async def api_prompt(
    text: str = Form(""),
    images: list[UploadFile] = File([]),
    video_ref: UploadFile | None = File(None),
    voice: UploadFile | None = File(None),
):
    text = text.strip()
    image_items = []
    for img in images[:config.MAX_PROMPT_IMAGES]:
        if not img.filename:
            continue
        if img.content_type not in config.ALLOWED_MIME:
            raise HTTPException(400, (
                f"«{img.filename}»: поддерживаются только PNG, JPEG и WebP. "
                "Фото с iPhone в формате HEIC нужно сначала конвертировать."
            ))
        data = await img.read()
        # ужимаем перед отправкой в LLM, поэтому допускаем крупные исходники
        if len(data) > config.MAX_IMAGE_BYTES * 3:  # ужимаем сами, можно крупнее
            raise HTTPException(400, f"«{img.filename}» слишком большой")
        if data:
            image_items.append((data, img.content_type))
    video_bytes = None
    if video_ref is not None and video_ref.filename:
        video_bytes = await _read_video_upload(video_ref)

    voice_bytes = None
    if voice is not None and voice.filename:
        voice_bytes = await voice.read()
        if len(voice_bytes) > config.MAX_AUDIO_BYTES:
            raise HTTPException(400, "Аудиофайл слишком большой")

    if not text and not image_items and video_bytes is None and not voice_bytes:
        raise HTTPException(400, "Дайте описание, картинку, видео или аудио")

    try:
        voice_desc = ""
        if voice_bytes:
            voice_desc = await run_in_threadpool(prompter.describe_voice, voice_bytes)
        result = await run_in_threadpool(
            prompter.build_prompt, text, image_items, video_bytes, voice_desc
        )
    except prompter.PromptError as e:
        raise HTTPException(502, str(e)) from e
    return {"prompt": result, "voice": voice_desc}


@app.post("/api/video/{job_id}/prompt")
async def api_video_to_prompt(job_id: str):
    """Обратный промпт: по кадрам готового ролика LLM пишет промпт,
    которым его можно воспроизвести."""
    try:
        path = await run_in_threadpool(video.download_video, job_id)
        result = await run_in_threadpool(
            prompter.build_prompt,
            # правила про людей и окружение задаются настройками и приходят
            # в системном промпте — здесь только сама задача
            "Приложены кадры видеоролика. Составь промпт, который максимально "
            "точно воспроизводит действие, план и движение камеры, стиль и "
            "темп этого ролика.",
            [],
            path.read_bytes(),
        )
    except video.VideoError as e:
        raise HTTPException(502, str(e)) from e
    except prompter.PromptError as e:
        raise HTTPException(502, str(e)) from e
    return {"prompt": result}


@app.get("/api/config")
async def api_config():
    """Лимиты и названия моделей для интерфейса — чтобы не дублировать
    настройки в HTML."""
    return config.public_settings()


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/files", StaticFiles(directory=config.UPLOADS_DIR), name="files")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, reload=True)
