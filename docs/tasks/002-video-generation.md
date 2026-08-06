# Задача 002: Генерация видео по фото и промпту

## Цель

Вторая вкладка на сайте: пользователь загружает фото, вводит промпт, получает
сгенерированное видео (image-to-video через aitunnel `/v1/videos`).

## API aitunnel (async)

1. `POST /v1/videos` — JSON: `model`, `prompt`, `size`, `duration`,
   `frame_images: [{type: image_url, image_url: {url: <data-url base64>},
   frame_type: first_frame}]` → `{id, status, polling_url}`
2. `GET /v1/videos/{id}` — поллинг: `pending` → `in_progress` →
   `completed | failed`
3. `completed`: скачиваем `unsigned_urls[0]` с заголовком Authorization
   (браузеру напрямую нельзя — проксируем через бэкенд)

## Конфигурация (.env)

| Переменная       | По умолчанию |
|------------------|--------------|
| `VIDEO_MODEL`    | `wan-2.6`    |
| `VIDEO_SIZE`     | `1280x720`   |
| `VIDEO_DURATION` | `5`          |

## Архитектура

- `app/video.py` — submit_video(image, mime, prompt) → job_id;
  job_status(job_id); download_video(url) (httpx, без openai SDK)
- `app/main.py`:
  - `POST /api/video` (multipart) → `{"id": ...}`
  - `GET /api/video/{id}` → `{"status": ..., "error": ...}`
  - `GET /api/video/{id}/file` → mp4 (прокси unsigned_urls с авторизацией)
- `static/index.html` — переключатель «Картинка / Видео», общие поля
  загрузки и промпта; для видео — поллинг каждые 5 с, результат в `<video>`

## Шаги

- [x] План
- [x] config: VIDEO_MODEL, VIDEO_SIZE, VIDEO_DURATION
- [x] app/video.py
- [x] endpoints в main.py
- [x] фронтенд: вкладка «Видео», поллинг, плеер, скачивание
- [ ] Проверка с реальным ключом (генерация платная, ~10–50 ₽ за ролик)

## Заметки

- Вход изображения передаём data-URL (base64) в `frame_images`; если провайдер
  потребует публичный URL — потребуется доработка (загрузка во временное
  хранилище).
- Задачи не храним на диске: id задачи живёт у aitunnel, бэкенд stateless.
