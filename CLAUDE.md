# images — редактирование изображений и генерация видео через LLM API

Сайт: загрузка картинки + промпт → отредактированное изображение или
сгенерированное видео (image-to-video) через aitunnel (OpenAI-совместимый
API). Без авторизации, без БД.

## Запуск

```bash
cp .env.example .env   # вписать AITUNNEL_API_KEY
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m app.main    # host/port берутся из .env (HOST, PORT)
# либо: .venv/bin/uvicorn app.main:app --reload --port 8000
```

## Структура

- `app/main.py` — FastAPI: статика, `POST /api/edit`, `POST /api/video`,
  `GET /api/video/{id}`, `GET /api/video/{id}/file` (прокси mp4 с авторизацией)
- `app/llm.py` — вызов aitunnel (`client.images.edit`), поддержка ответа
  как `b64_json`, так и `url`
- `app/video.py` — image-to-video через `POST /v1/videos` (async-задача:
  submit → поллинг статуса → скачивание `unsigned_urls` с Bearer-заголовком);
  картинка передаётся как data-URL в `frame_images`; видео с персонажем —
  фото как data-URL в `input_references` (модель `REFERENCE_VIDEO_MODEL`,
  поддерживает не каждая — см. `/public/aitunnel/models/videos`);
  правка готового видео — исходник как `video_url` + фото персонажей
  в `input_references` (модель `VIDEO_EDIT_MODEL`: aleph-2 / hailuo-3);
  размер и длительность автоподгоняются под модель по публичному каталогу
  `/public/aitunnel/models/videos` (`_fit_size` / `_fit_duration`)
- `app/characters.py` — «персонажи»: наборы фото в `data/characters/{id}/`
  (meta.json + до 5 фото), CRUD через `/api/characters*`
- `app/history.py` — история видео в `data/videos.json` (у aitunnel нет
  list-endpoint'а); статусы активных задач дообновляются при `GET /api/videos`
- `app/prompter.py` — вкладка «Промпт»: текст + картинки + кадры из видео
  (ffmpeg) → chat.completions (`PROMPT_MODEL`, по умолчанию grok-4.5);
  разбор голоса — `VOICE_MODEL` (аудио-вход) + `app/pitch.py` (F0 в герцах)
- `app/chat.py` — вкладка «Чат» (`CHAT_MODEL`); история и системный промпт
  живут в localStorage браузера, на сервере не хранятся
- `app/config.py` — настройки из `.env` (ключ, base_url, модель, размер)
- `static/index.html` — весь фронтенд одним файлом, vanilla JS
- `docs/tasks/` — планы задач; актуальный: `001-image-edit-site.md`

## Соглашения

- Python 3.12, venv в `.venv`
- Модель и base_url меняются только через `.env`, не хардкодить
- Фронтенд без сборщиков и фреймворков — один HTML-файл
- Секреты не коммитить: `.env` в `.gitignore`