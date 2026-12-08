# Заявка в SignPath Foundation

Подаётся владельцем репозитория через https://signpath.org/ (Sign in with GitHub).
Перед подачей репозиторий должен быть публичным, с лицензией и политикой подписи.

Данные для формы:

- Project name: **YandexTranscribe**
- Repository: **https://github.com/AlexSmol321/YandexTranscribe**
- License: **MIT**
- Website: **https://transcribe.slscustom.ru**
- Code signing policy: **https://transcribe.slscustom.ru/code-signing**
- Privacy policy: **https://transcribe.slscustom.ru/privacy**
- Maintainer: **AlexSmol321**
- Build system: **GitHub Actions**
- Artifact: **Transcribe-windows.zip** (`windows-latest`)
- Release: **https://github.com/AlexSmol321/YandexTranscribe/releases**
- Signed files: `Transcribe.exe`, `whisper/whisper-cli.exe`, `llama/llama-server.exe`
- Third-party: FFmpeg GPLv3, whisper.cpp/llama.cpp MIT, Qwen Apache-2.0, Python PSF;
  уведомления и исходники — `THIRD_PARTY_NOTICES.txt`, `LICENSES/GPL-3.0.txt`.

После одобрения SignPath выдаст organization/project/signing-policy/artifact-configuration
и API token. Их нужно добавить в GitHub Secrets и заменить/дополнить шаг подписи
на `signpath/github-action-submit-signing-request`.
