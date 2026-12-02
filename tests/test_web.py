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


def test_redirects_to_login(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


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
    assert client.get("/", follow_redirects=False).status_code == 303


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
