"""Small HTTPS helper with an explicit, portable trust store.

The uv-managed interpreter does not always inherit the macOS trust store, so
chain RPC and artifact downloads use certifi when it is available.
"""

from __future__ import annotations

import ssl
import urllib.request


def ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def open_url(request: urllib.request.Request, timeout: float = 30.0):
    url = request.full_url or ""
    if url.startswith("https://"):
        return urllib.request.urlopen(request, timeout=timeout, context=ssl_context())
    return urllib.request.urlopen(request, timeout=timeout)
