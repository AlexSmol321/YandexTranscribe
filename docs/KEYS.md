# Ключи Yandex SpeechKit и DeepSeek

Оба ключа вводятся в интерфейсе: **Настройки → Yandex SpeechKit / DeepSeek**.
Значения шифруются ключом, производным от `SECRET_KEY`, лежат в SQLite (`settings`)
и наружу отдаются только маской `••••1234`.

## Yandex SpeechKit

1. В Yandex Cloud создайте сервисный аккаунт в каталоге, где включён SpeechKit.
2. Выдайте роль `ai.speechkit-stt.user`.
3. Создайте API-ключ:
   ```bash
   yc iam api-key create --service-account-name <имя> --description "transcribe"
   ```
4. В настройках сервиса укажите ключ, Folder ID каталога и тип «API-ключ».
5. Нажмите «Проверить ключ»: сервис распознает короткий сигнал через v3 и ответит
   «Ключ принят, SpeechKit v3 отвечает».

Для проверки тем же ключом можно распознать короткий файл:

```bash
curl -s -X POST https://stt.api.cloud.yandex.net/stt/v3/recognizeFileAsync \
  -H "Authorization: Api-Key <key>" -H "Content-Type: application/json" \
  -d '{"content":"<base64 ogg opus>","recognitionModel":{"model":"general",
       "audioFormat":{"containerAudio":{"containerAudioType":"OGG_OPUS"}},
       "textNormalization":{"textNormalization":"TEXT_NORMALIZATION_ENABLED","literatureText":true}}}'
```

## DeepSeek

1. Создайте ключ на https://platform.deepseek.com (раздел API keys).
2. Вставьте его в «Настройки → DeepSeek».
3. Модели: `deepseek-flash` (V4.1 Flash, быстрая) или `deepseek-v4-pro` (максимум качества).
4. «Режим размышления» включает thinking — медленнее и дороже, нужен для сложных разборов.

Проверка: кнопка «Проверить ключ» запрашивает список моделей и, если шлюз его не отдаёт,
делает минимальный chat-запрос.

## Ротация

- Вставьте новый ключ в настройках и сохраните — старый заменится.
- «Удалить сохранённый ключ» очищает значение; ИИ-опции отключаются до нового ключа.
- Если меняется `SECRET_KEY`, сохранённые ключи прочитать нельзя — введите их заново.
