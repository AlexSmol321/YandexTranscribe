# Подпись Windows-сборки

`Transcribe.exe` и движки подписываются Authenticode, если в GitHub Actions заданы секреты:

- `WINDOWS_PFX_BASE64` — сертификат `.pfx`, закодированный в base64;
- `WINDOWS_PFX_PASSWORD` — пароль `.pfx` (можно пустой).

Workflow сам подписывает:

```
Transcribe.exe
whisper/whisper-cli.exe
llama/llama-server.exe
```

и проверяет подпись через `signtool verify /pa`. Без секретов сборка остаётся неподписанной.

## Как добавить сертификат

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("codesign.pfx")) | Set-Clipboard
```

Вставьте значение в GitHub → Settings → Secrets and variables → Actions → `WINDOWS_PFX_BASE64`,
пароль — в `WINDOWS_PFX_PASSWORD`.

Сертификат должен быть **code signing** с EKU Code Signing, не TLS. Для OV/EV на токене
экспорт `.pfx` может быть недоступен — тогда нужен облачный сервис подписи (SignPath,
Azure Trusted Signing) или подпись на машине с токеном.

## Варианты получения сертификата

- **SignPath Foundation** — бесплатно для open source, но требует публичный репозиторий,
  OSI-лицензию, отсутствие проприетарных компонентов и заявку с проверкой:
  https://signpath.org/terms.html
- **Платный OV/EV** у Certum/Sectigo/SSL.com — требует проверку личности/организации;
  EV предпочтительнее для репутации SmartScreen; оплата и доступность из РФ могут быть проблемой.
- **Azure Trusted Signing** — публичная подпись для индивидуальных разработчиков из США/Канады;
  для РФ недоступна.
- **Самоподписанный сертификат** — не проходит Smart App Control и не даёт доверия другим
  пользователям; подходит только для внутренних AppLocker-сценариев с ручной установкой корня.

## Проверка подписи

```powershell
Get-AuthenticodeSignature .\Transcribe.exe | Format-List Status, SignerCertificate
```

`Status` должен быть `Valid`.
