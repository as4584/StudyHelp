"""The one place an outbound HTTP client is built.

Every client ignores the host's proxy environment (``trust_env=False``). httpx reads
``HTTP(S)_PROXY`` / ``NO_PROXY`` while *constructing* a client, and a ``NO_PROXY`` holding
bracketed IPv6 entries (``[::1]``, common in sandboxes, CI and containers) makes that raise
``httpx.InvalidURL`` before any request is made (#25, #72, #84). A provider endpoint never
goes through a host proxy here, so there is nothing to inherit.

``tests/unit/test_http_client_guard.py`` fails if any other module builds an httpx client
directly, so the defect cannot come back one call site at a time.
"""

from typing import Any

import httpx


def http_client(**kwargs: Any) -> httpx.AsyncClient:
    """An async client that never reads proxy settings from the environment."""
    kwargs["trust_env"] = False
    return httpx.AsyncClient(**kwargs)


def sync_http_client(**kwargs: Any) -> httpx.Client:
    """The blocking twin of :func:`http_client` (Stripe's SDK builds sync clients too)."""
    kwargs["trust_env"] = False
    return httpx.Client(**kwargs)
