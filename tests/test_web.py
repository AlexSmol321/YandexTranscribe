import re
from urllib.parse import unquote


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" content="([^"]+)"', html)
    if not match:
        match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match, "csrf не найден"
    return match.group(1)


def login(client):
    page = client.get("/login")
    assert page.status_code == 200
    response = client.post(
        "/login",
        data={"login": "demo", "password": "demo2026", "next": "/"},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_anonymous_root_shows_login(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 200
    assert 'name="login"' in response.text
    assert 'property="og:title"' in response.text
    assert "/static/og.png" in response.text


def test_wrong_password(client):
    response = client.post("/login", data={"login": "demo", "password": "nope", "next": "/"})
    assert response.status_code == 401
    assert "Неверный логин или пароль" in response.text


def test_login_and_dashboard(client):
    login(client)
    page = client.get("/")
    assert page.status_code == 200
    assert "Последние записи" in page.text
    assert "Расходы" in page.text


def test_admin_billing_page(client):
    page = client.get("/billing")
    assert page.status_code == 200
    assert "Тариф" in page.text
    assert "SpeechKit" in page.text


def test_csrf_required_for_settings(client):
    response = client.post("/settings/yandex", data={"api_key": "x"})
    assert response.status_code == 403


def test_save_and_mask_keys(client):
    page = client.get("/settings")
    token = csrf_from(page.text)
    response = client.post(
        "/settings/yandex",
        data={"csrf": token, "api_key": "AQVNtestkey1234", "folder_id": "b1gTEST", "auth": "api_key"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    page = client.get("/settings")
    assert "••••" in page.text
    assert "AQVNtestkey1234" not in page.text
    assert "b1gTEST" in page.text


def test_settings_tabs(client):
    login(client)
    page = client.get("/settings")
    for tab in ("speech", "ai", "users", "pricing", "system"):
        assert f'data-settings-tab="{tab}"' in page.text
    assert 'data-settings-section="speech"' in page.text
    assert 'data-settings-section="ai"' in page.text
    assert "settings-tabs" in page.text


def test_save_pricing(client):
    page = client.get("/settings")
    token = csrf_from(page.text)
    response = client.post(
        "/settings/pricing",
        data={"csrf": token, "stt_price": "0,1626", "usd_rub": "83,0415"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "Тарифы сохранены" in unquote(response.headers["location"])


def test_logout(client):
    page = client.get("/")
    token = csrf_from(page.text)
    response = client.post("/logout", data={"csrf": token}, follow_redirects=False)
    assert response.status_code == 303
    after = client.get("/", follow_redirects=False)
    assert after.status_code == 200
    assert 'name="login"' in after.text


def test_download_page_and_missing_file(client):
    page = client.get("/download")
    assert page.status_code == 200
    assert "для Windows" in page.text
    assert "Как запустить" in page.text
    assert client.get("/download/windows").status_code == 404


def test_dist_upload_and_download(client):
    login(client)
    page = client.get("/settings")
    token = csrf_from(page.text)
    payload = b"PK\x05\x06" + b"\x00" * 18
    response = client.post(
        "/settings/dist",
        data={"csrf": token},
        files={"file": ("Transcribe-windows.zip", payload, "application/zip")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "Дистрибутив загружен" in unquote(response.headers["location"])

    page = client.get("/download")
    assert "Скачать ZIP" in page.text
    download = client.get("/download/windows")
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/zip"
    assert download.content == payload


def test_og_image_and_robots(client):
    page = client.get("/")
    assert 'property="og:image"' in page.text
    assert "/static/og.png" in page.text
    image = client.get("/static/og.png")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert len(image.content) > 10_000
    robots = client.get("/robots.txt").text
    assert "TelegramBot" in robots


def test_audio_stream(client):
    login(client)
    import uuid

    from app.config import Config
    from app.db import execute, utcnow

    job_id = uuid.uuid4().hex[:20]
    execute(
        "INSERT INTO jobs (id, user_id, title, filename, language, created_at, updated_at) "
        "VALUES (?, 1, 'audio', 'a.m4a', 'ru-RU', ?, ?)",
        (job_id, utcnow(), utcnow()),
    )
    path = Config.AUDIO_DIR / f"{job_id}.m4a"
    try:
        assert client.get(f"/jobs/{job_id}/audio").status_code == 404
        path.write_bytes(b"\x00\x00\x00\x18ftypM4A" + b"0" * 64)
        response = client.get(f"/jobs/{job_id}/audio", headers={"Range": "bytes=0-3"})
        assert response.status_code == 206
        assert response.headers["content-type"] == "audio/mp4"
        assert len(response.content) == 4
    finally:
        execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        path.unlink(missing_ok=True)


def test_guide_page(client):
    page = client.get("/guide")
    assert page.status_code == 200
    assert "Ключ Yandex SpeechKit" in page.text
    assert "/static/guide/yandex.png" in page.text
    image = client.get("/static/guide/yandex.png")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"


def test_offline_status_api(client):
    login(client)
    response = client.get("/api/offline/status")
    assert response.status_code == 200
    payload = response.json()
    assert "installed" in payload
    assert "models" in payload
    assert "binary" in payload


def test_local_ai_status_api(client):
    login(client)
    response = client.get("/api/local-ai/status")
    assert response.status_code == 200
    payload = response.json()
    assert "installed" in payload
    assert "models" in payload
    assert payload["configured"] is False


def test_ssl_context_uses_bundle():
    import ssl

    from app.net import ssl_context

    context = ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_sample_recording_download(client):
    response = client.get("/download/sample")
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mp4"
    assert len(response.content) > 100_000


def test_windows_diagnostics_download(client):
    bat = client.get("/download/diagnostics.bat")
    assert bat.status_code == 200
    assert b"powershell" in bat.content
    ps1 = client.get("/download/diagnostics.ps1")
    assert ps1.status_code == 200
    assert "Get-ComputerInfo" in ps1.text
    assert "Win32_DeviceGuard" in ps1.text


def test_disable_sac_reg_download(client):
    response = client.get("/download/disable-smart-app-control.reg")
    assert response.status_code == 200
    assert b"VerifiedAndReputablePolicyState" in response.content
    assert b"dword:00000000" in response.content


def test_legal_pages(client):
    privacy = client.get("/privacy")
    assert privacy.status_code == 200
    assert "Политика конфиденциальности" in privacy.text
    signing = client.get("/code-signing")
    assert signing.status_code == 200
    assert "SignPath Foundation" in signing.text
    assert "Free code signing provided by SignPath.io" in signing.text
