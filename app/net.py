"""HTTPS-запросы с проверкой сертификатов.

В портативной Windows-сборке у Python нет системного CA-бандла, поэтому
используем cacert.pem из certifi (он кладётся в дистрибутив).
"""
from __future__ import annotations

import ssl
import urllib.request
from functools import lru_cache


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001 — на Linux хватит системного набора
        return ssl.create_default_context()


def urlopen(request, timeout: float = 60):
    return urllib.request.urlopen(request, timeout=timeout, context=ssl_context())
