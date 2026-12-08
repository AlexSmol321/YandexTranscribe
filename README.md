# Транскрибация

Веб-сервис расшифровки аудио и видео: Yandex SpeechKit превращает запись в текст,
DeepSeek — в краткое содержание, протокол встречи, список задач и ответы на вопросы.

Демо на общем стенде: **https://transcribe.slscustom.ru** (A-запись на `178.72.151.232`,
сертификат Let's Encrypt). Технический адрес: `https://transcribe.178-72-151-232.sslip.io`.

Скачать Windows-версию: **https://transcribe.slscustom.ru/download**.

Вход: `demo` / `demo2026`. Ключ Yandex SpeechKit уже сохранён на стенде; ключ DeepSeek
вставляется в «Настройки → DeepSeek» — после этого включаются кнопки ИИ-разбора.

![Записи и загрузка](docs/screens/dashboard.png)

## Что умеет

- Вход по логину и паролю, роли `admin` / `user`, управление пользователями.
- Загрузка MP3, WAV, M4A, OGG/Opus, FLAC, MP4, MOV, MKV, WEBM до 500 МБ и 4 часов.
- Распознавание Yandex SpeechKit на русском, английском, казахском, узбекском,
  турецком, немецком, французском, испанском, итальянском, португальском, польском.
- Yandex SpeechKit v3: пунктуация, числительные и таймкоды слов; Object Storage не нужен.
- Длинные записи автоматически режутся по паузам на части, каждая уходит одним запросом.
- Плеер в карточке записи: клик по предложению перематывает на его начало.
- Текст с таймкодами, сегменты, экспорт TXT / SRT / JSON.
- Учёт затрат в рублях: минуты SpeechKit и токены DeepSeek (peak/off-peak), страница «Расходы».
- ИИ-разбор через новый API DeepSeek (`deepseek-flash`, `deepseek-v4-pro`, thinking-режим).
- Офлайн-распознавание в Windows-версии: Whisper Tiny уже в дистрибутиве, остальные модели скачиваются из приложения.
- Офлайн-ИИ в Windows-версии: llama.cpp + Qwen скачиваются и запускаются одной кнопкой.
- Ключи вводятся в интерфейсе в разделе «Настройки», шифруются и не попадают в git.

## Как выглядит

| Запись и ИИ-разбор | Расходы |
|---|---|
| ![Запись](docs/screens/job.png) | ![Расходы](docs/screens/billing.png) |

Настройки с ключами: ![Настройки](docs/screens/settings.png)

## Windows-версия

Портативный дистрибутив для ноутбука лежит на демо-сайте: **[/download](https://transcribe.slscustom.ru/download)**
(технический адрес — `https://transcribe.178-72-151-232.sslip.io/download`).
ZIP с `Transcribe.exe`, Python и ffmpeg (около 100 МБ): распаковать, запустить,
браузер откроется на `http://127.0.0.1:8765`. При первом запуске открывается
встроенная инструкция `/guide`; она же доступна из меню «Помощь» и из ZIP
(`README-WINDOWS.txt`). Подробности — [docs/WINDOWS.md](docs/WINDOWS.md).

![Скачать для Windows](docs/screens/download.png)

Сборка — GitHub Actions на Windows: `gh workflow run build-windows.yml`, артефакт
`Transcribe-windows`, затем загрузка ZIP в «Настройки → Windows-дистрибутив».

## Как устроено

```
Браузер ──HTTPS──► Caddy (hub) ──► контейнер transcribe:8000
                                        │
                        FastAPI + SQLite │ /data
                                        ├── ffmpeg: WAV 16 кГц, поиск паузы
                                        ├── SpeechKit sync v1 (куски ≤ 28 с)
                                        └── DeepSeek chat/completions
```

Аудио кодируется в OggOpus и уходит в SpeechKit v3 как base64: пунктуатор и таймкоды
слов приходят в одном ответе, без Object Storage. Записи длиннее 40 минут режутся
по паузам на части. Стоимость распознавания считается по секундам (минимум 15 секунд
на запрос), стоимость DeepSeek — по фактическим токенам с учётом peak/off-peak.

Подробности — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) и [docs/KEYS.md](docs/KEYS.md).

## Локальный запуск

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATA_DIR="$PWD/data" SECRET_KEY="local-dev-secret" ADMIN_LOGIN=demo ADMIN_PASSWORD=demo2026
uvicorn app.main:app --reload --port 8000
```

Откройте http://127.0.0.1:8000, войдите `demo` / `demo2026`, затем «Настройки»:
вставьте API-ключ Yandex SpeechKit, Folder ID и ключ DeepSeek, нажмите «Проверить ключ».

## Деплой на общий стенд

```bash
python3 /Volumes/T9/Projects/demos-infra/cli/demohub.py deploy
```

Секреты стенда — в `secrets/demo.env` (в git и в архив не попадают). Ключи API
живут в SQLite на томе `/data` и переживают передеплой.

## Переменные окружения

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `SECRET_KEY` | подпись сессий и шифрование ключей | dev-заглушка (не для стенда) |
| `ADMIN_LOGIN` / `ADMIN_PASSWORD` | первый администратор | `demo` / `demo2026` |
| `DATA_DIR` | база, загрузки, временные файлы | `./data` |
| `MAX_FILE_MB` | предел размера файла | `500` |
| `MAX_DURATION_MIN` | предел длительности | `240` |
| `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | стартовые значения DeepSeek | `https://api.deepseek.com` / `deepseek-flash` |
| `PRICING_STT_PER_15S` | стартовая цена SpeechKit, ₽ / 15 с | `0.1626` |
| `PRICING_USD_RUB` | стартовый курс USD → RUB | `83.0415` |

Ключи Yandex/DeepSeek можно задать и через `YANDEX_STT_API_KEY`, `YANDEX_FOLDER_ID`,
`DEEPSEEK_API_KEY` — они используются только при первом заполнении базы.

## Стоимость

Учёт ведётся в рублях и виден на странице «Расходы» и в карточке каждой записи.

- **SpeechKit v3 async**: минимум 15 секунд за запрос, дальше посекундно; 0,1515 ₽ / 15 с
  (≈ 0,61 ₽ за минуту, ≈ 36 ₽ за час). Пример: 80 секунд записи = 0,81 ₽.
- **DeepSeek**: по фактическим токенам из ответа API, цены peak/off-peak, курс USD
  задаётся в настройках. Короткий разбор обычно стоит 0,05–0,2 ₽.
- Оплата не подключена: сервис только считает, баланс не списывает.

## Права и лимиты

- Обычный пользователь видит только свои записи, администратор — все.
- Файлы удаляются сразу после распознавания; в `/data` остаются только текст и сегменты.
- Ключи в интерфейсе показываются маской из четырёх последних символов.
- Вход ограничен 10 попытками за 10 минут с одного IP.
- ИИ-разбор — не больше 40 запросов в час на пользователя.
- Демо закрыто от индексации: `robots.txt` и заголовок `X-Robots-Tag: noindex`.

## Тесты

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
```
