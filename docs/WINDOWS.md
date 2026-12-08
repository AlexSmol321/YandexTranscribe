# Windows-дистрибутив

Портативная сборка сервиса для ноутбука: внутри Python 3.12, зависимости и ffmpeg,
устанавливать ничего не нужно.

## Что получает пользователь

`Transcribe-windows.zip` (около 177 МБ):

```
Transcribe\
  Transcribe.exe        запуск сервиса
  ffmpeg.exe            извлечение звука и нарезка
  ffprobe.exe
  README-WINDOWS.txt
  whisper\             статический whisper-cli + Whisper Tiny (75 МБ)
  llama\               статический llama-server (локальный ИИ)
  _internal\            Python и зависимости
```

После первого запуска рядом появляется `data\`: база, зашифрованные ключи, журналы
и аудио для встроенного плеера (AAC, ≈ 20 МБ на час записи).

Первый запуск открывает встроенную инструкцию `/guide`; она же доступна из меню
«Помощь», с логина и из `README-WINDOWS.txt` внутри архива.

## Запуск

1. Распаковать архив, например в `C:\Transcribe`.
2. Запустить `Transcribe.exe`.
3. Браузер откроется на `http://127.0.0.1:8765`, вход `demo` / `demo2026`.
4. В «Настройках» вставить ключ Yandex SpeechKit; YandexGPT использует его же
   (роль `ai.languageModels.user`). Для полного офлайна Tiny уже включена.

Порт можно изменить переменной `TRANSCRIBE_PORT`. Если папка с exe доступна только
для чтения (Program Files), данные уходят в `%LOCALAPPDATA%\Transcribe\data`.

## Сборка

Собирается на Windows-раннере GitHub Actions:

```bash
gh workflow run build-windows.yml
gh run watch
gh run download <run-id> -n Transcribe-windows
```

Локально (на Windows):

```powershell
pip install -r requirements.txt pyinstaller
# положить ffmpeg.exe и ffprobe.exe в windows\
pyinstaller windows/transcribe.spec --noconfirm
```

Артефакт: `dist/Transcribe/`. Внутри workflow дополнительно скачивает ffmpeg
(gyan.dev, essentials), запускает exe, проверяет `/healthz` и `/login`, затем
упаковывает ZIP.

## Публикация на стенде

1. Открыть **Настройки → Windows-дистрибутив**.
2. Загрузить ZIP (до 400 МБ). Он ляжет в `/data/dist/Transcribe-windows.zip`
   и переживёт передеплой.
3. Страница `https://<стенд>/download` покажет версию, размер, SHA-256 и кнопку.

Скачивание публичное, чтобы ссылку можно было отправить заказчику без демо-доступа.

## Офлайн-распознавание

В собранный дистрибутив входит `whisper/whisper-cli.exe` (собирается из
whisper.cpp v1.9.6 в GitHub Actions). Модели скачиваются из приложения
(«Настройки → Офлайн-распознавание») в `data/offline/models`:

| Модель | Размер | Когда |
|---|---:|---|
| Tiny | 75 МБ | уже в комплекте, первое распознавание |
| Base | 142 МБ | быстрая оценка |
| Small | 465 МБ | рекомендуется |
| Medium | 1,5 ГБ | точнее, медленнее |

После загрузки движок переключается на локальный, стоимость 0 ₽, Yandex-ключ
не нужен. Обработка идёт на CPU; Small обычно тратит 15–40 минут на час аудио.
Локальный ИИ: «Настройки → Локальный ИИ» использует встроенный статический
llama-server (без llama.dll) и скачивает GGUF-модель Qwen 1.5B (1,1 ГБ) или 3B (2,0 ГБ), запускает
llama-server на `127.0.0.1:11435` и переключает DeepSeek на локальный API.
Стоимость локального ИИ — 0 ₽; обратно в облако — кнопкой «Выключить локальный ИИ».

## Ограничения

- Файл не подписан: SmartScreen попросит «Подробнее → Выполнить всё равно».
- HTTPS работает через встроенный CA-бандл certifi; при корпоративном
  TLS-прокси нужно установить его корневой сертификат в Windows.
- Whisper собран статически (`BUILD_SHARED_LIBS=OFF`), поэтому `whisper.dll`
  в дистрибутиве нет — это лечит ошибку «not designed to run on Windows».
- Антивирус может проверять PyInstaller-exe дольше обычного.
- Распознавание и ИИ по-прежнему облачные (Yandex SpeechKit, DeepSeek); офлайн-режима нет.
- Обновление: заменить папку программы, папку `data` сохранить.
