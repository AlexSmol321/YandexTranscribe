# Windows-дистрибутив

Портативная сборка сервиса для ноутбука: внутри Python 3.12, зависимости и ffmpeg,
устанавливать ничего не нужно.

## Что получает пользователь

`Transcribe-windows.zip` (около 100 МБ):

```
Transcribe\
  Transcribe.exe        запуск сервиса
  ffmpeg.exe            извлечение звука и нарезка
  ffprobe.exe
  README-WINDOWS.txt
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
4. В «Настройках» вставить ключи Yandex SpeechKit и DeepSeek.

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
| Base | 142 МБ | быстрая оценка |
| Small | 465 МБ | рекомендуется |
| Medium | 1,5 ГБ | точнее, медленнее |

После загрузки движок переключается на локальный, стоимость 0 ₽, Yandex-ключ
не нужен. Обработка идёт на CPU; Small обычно тратит 15–40 минут на час аудио.
Локальный ИИ — через Ollama (`http://127.0.0.1:11434/v1`).

## Ограничения

- Файл не подписан: SmartScreen попросит «Подробнее → Выполнить всё равно».
- Антивирус может проверять PyInstaller-exe дольше обычного.
- Распознавание и ИИ по-прежнему облачные (Yandex SpeechKit, DeepSeek); офлайн-режима нет.
- Обновление: заменить папку программы, папку `data` сохранить.
