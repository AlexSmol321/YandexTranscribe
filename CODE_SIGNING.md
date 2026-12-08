# Code signing policy

**Free code signing provided by SignPath.io, certificate by SignPath Foundation.**

Project: **YandexTranscribe** — Windows transcription client and local web UI.
Repository: https://github.com/AlexSmol321/YandexTranscribe
Website: https://transcribe.slscustom.ru
Maintainer: **AlexSmol321** (GitHub: [@AlexSmol321](https://github.com/AlexSmol321))
License: MIT (see [LICENSE](LICENSE))

## What is signed

Only release builds produced by GitHub Actions from this public repository are signed:

- `Transcribe.exe`
- `whisper/whisper-cli.exe`
- `llama/llama-server.exe`

The bundled third-party `ffmpeg.exe` / `ffprobe.exe` are not signed by this project; they are
distributed under GPLv3 with their own notices (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

## Build and release process

1. Changes are merged to `main` through pull requests and reviewed by the maintainer.
2. CI builds the Windows distribution with `.github/workflows/build-windows.yml`.
3. The GitHub Actions artifact `Transcribe-windows` is the only input accepted for signing.
4. Signing is requested through SignPath from the release workflow; no manual signing of arbitrary files.
5. The signed artifact is uploaded to the project download page and the GitHub release.

## Roles

- **Maintainer / signer approver:** AlexSmol321.
- **Build system:** GitHub Actions, repository `AlexSmol321/YandexTranscribe`.
- **Signing service:** SignPath Foundation. SignPath is the publisher of the signed OSS artifact.

Only the maintainer can approve a signing request. Contributors cannot trigger signing.
Pull requests from forks do not receive signing credentials.

## Verification

Users can verify the signature on Windows:

```powershell
Get-AuthenticodeSignature .\Transcribe.exe | Format-List Status, SignerCertificate
```

`Status` must be `Valid`, and the signer must be **SignPath Foundation**.

## Privacy

Privacy policy: [PRIVACY.md](PRIVACY.md) · https://transcribe.slscustom.ru/privacy

## Contact

Security and signing questions: GitHub Issues — https://github.com/AlexSmol321/YandexTranscribe/issues
