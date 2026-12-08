# Privacy policy / Политика конфиденциальности

Effective: 2026-12-08

## Local Windows version

- The application runs on your computer. Recordings, transcripts, settings and API keys are stored in the `data` folder next to `Transcribe.exe`.
- We do not collect telemetry, analytics, advertising identifiers or crash reports.
- API keys are encrypted at rest with a key stored on your computer. They are sent only to the service you configured (Yandex Cloud for SpeechKit/YandexGPT, DeepSeek if enabled).
- Audio and transcript text are sent to Yandex SpeechKit / YandexGPT only to perform the requested operation. When local Whisper or local llama.cpp is used, no audio or text leaves the computer; the model download uses HTTPS.
- You can delete recordings from the application; deleting a recording removes its stored audio and transcript.

## Cloud demo (transcribe.slscustom.ru)

- Account data: login, password hash, role, creation date.
- Recordings and transcripts are stored on the server until you delete them or the demo data is removed.
- The uploaded original file is deleted after processing; a compressed audio track for the player is kept with the recording.
- API keys entered in Settings are encrypted at rest and are not displayed in full.
- Server logs may contain IP address, request time, status and error text for security and troubleshooting.
- We do not sell personal data and do not use it for advertising.
- Cookies: a single session cookie is used for authentication; no tracking cookies.

## Third parties

- **Yandex Cloud** — speech recognition and YandexGPT processing: https://yandex.ru/legal/cloud_privacy/
- **DeepSeek** — optional AI provider, only if enabled by the administrator: https://www.deepseek.com/privacy
- **GitHub** — source code and release downloads: https://docs.github.com/en/site-policy/privacy-policies/github-privacy-statement

## Contact

Privacy questions: GitHub Issues — https://github.com/AlexSmol321/YandexTranscribe/issues
