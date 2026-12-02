from app.security import (
    decrypt_secret,
    encrypt_secret,
    hash_password,
    make_session,
    mask_secret,
    read_session,
    verify_password,
)


def test_password_hashing_roundtrip():
    stored = hash_password("s3cret-pass")
    assert stored.startswith("scrypt$")
    assert verify_password("s3cret-pass", stored)
    assert not verify_password("wrong", stored)


def test_password_hashes_are_salted():
    assert hash_password("same") != hash_password("same")


def test_session_roundtrip_and_tamper():
    cookie, csrf = make_session(1, "demo", "admin")
    payload = read_session(cookie)
    assert payload["u"] == 1 and payload["r"] == "admin" and payload["c"] == csrf
    body, _, sig = cookie.rpartition(".")
    assert read_session(body + "." + ("0" * len(sig))) is None
    assert read_session("garbage") is None


def test_secret_encryption():
    token = encrypt_secret("AQVN-secret-key")
    assert token.startswith("enc:v1:")
    assert "AQVN" not in token
    assert decrypt_secret(token) == "AQVN-secret-key"
    assert decrypt_secret("plain-value") == "plain-value"


def test_mask():
    assert mask_secret("AQVNabcdefgh1234").endswith("1234")
    assert "abcdefgh" not in mask_secret("AQVNabcdefgh1234")
    assert mask_secret("") == ""
