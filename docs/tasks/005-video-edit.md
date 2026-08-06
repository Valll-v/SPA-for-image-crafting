# Задача 005: Замена в видео (video-to-video)

## Суть

Режим «Замена в видео» на вкладке «Видео»: загружается готовый ролик
(5–15 с, до 30 МБ), опционально выбираются персонажи, промптом описывается
правка («замени рыжего парня на человека с референсного фото»).

## API

`POST /v1/videos`, модель `VIDEO_EDIT_MODEL` (по умолчанию `aleph-2`,
альтернатива `hailuo-3` — вдвое дешевле):

```json
{
  "model": "aleph-2",
  "prompt": "...",
  "input_references": [
    {"type": "video_url", "video_url": {"url": "data:video/mp4;base64,..."}},
    {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}
  ]
}
```

`size`/`duration` не передаём — модель сохраняет параметры исходника.
Конвейер (поллинг, кэш, история) общий с задачами 002–004.

## Выяснено зондами схемы (бесплатные 400-ки и failed-задачи, 2026-08-05)

| | видео data-URL | фото-референсы | вывод |
|---|---|---|---|
| aleph-2 (Runway) | да (маппится в `videoUri`) | НЕТ («Unrecognized key: references») | правка только промптом |
| hailuo-3 | НЕТ («use a publicly accessible direct URL») | да (data-URL ок) | замена по фото, но видео — публичным URL |

Итоговая схема:
- без персонажей → `VIDEO_EDIT_MODEL` (aleph-2), видео data-URL'ом —
  работает локально из коробки;
- с персонажами → `VIDEO_EDIT_REF_MODEL` (hailuo-3), загруженное видео
  сохраняется в `data/uploads/` и раздаётся на `/files/{uuid}.mp4`;
  наружу его отдаёт `PUBLIC_BASE_URL` (деплой или туннель cloudflared/ngrok).
  Без PUBLIC_BASE_URL — понятная 400-ка с объяснением.

Прочее: модерация может отклонять узнаваемый киноматериал; цена
aleph-2 ~47.6 ₽/с, hailuo-3 ~22.1 ₽/с; у Runway лимит на размер data-URI —
большие ролики могут не пройти (увидим по ошибке API).

## Статусы

- [x] config: VIDEO_EDIT_MODEL, VIDEO_EDIT_REF_MODEL, PUBLIC_BASE_URL,
  лимиты видео (30 МБ, mp4/webm/mov)
- [x] video.submit_video_edit(), main.py: source_video в POST /api/video,
  раздача `data/uploads` на `/files`
- [x] фронтенд: режим «Замена в видео», загрузка ролика с превью,
  опциональный выбор персонажей (до 3, по 3 фото максимум)
- [ ] платный тест: aleph-2 промптом (локально) и hailuo-3 с персонажем
  (нужен PUBLIC_BASE_URL)
