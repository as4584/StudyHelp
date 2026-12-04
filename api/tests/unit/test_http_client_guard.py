"""Guards for the proxy-environment defect class (#25, #72, #84).

httpx reads the host's proxy settings while *constructing* a client. A ``NO_PROXY`` with
bracketed IPv6 entries makes that raise ``InvalidURL`` before any request, so every
outbound client must come from ``app.core.http`` (``trust_env=False``).
"""

import ast
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.core.http import http_client, sync_http_client

APP = Path(__file__).resolve().parents[2] / "app"
FACTORY = APP / "core" / "http.py"
BAD_NO_PROXY = "localhost,127.0.0.1,::1,[::1],fd8b:4f84:7d32:99::1,[fd8b:4f84:7d32:99::1]"
CLIENTS = {"AsyncClient", "Client"}


def _direct_constructions(source: str) -> list[int]:
    """Lines where a file builds an httpx client itself (``httpx.Client(...)`` or an
    imported ``AsyncClient(...)``)."""
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in CLIENTS:
                if isinstance(f.value, ast.Name) and f.value.id == "httpx":
                    found.append(node.lineno)
            elif isinstance(f, ast.Name) and f.id in CLIENTS:
                found.append(node.lineno)
    return found


def test_no_module_builds_an_httpx_client_directly() -> None:
    offenders = {
        str(p.relative_to(APP.parent)): lines
        for p in sorted(APP.rglob("*.py"))
        if p != FACTORY and (lines := _direct_constructions(p.read_text(encoding="utf-8")))
    }
    assert not offenders, (
        "build outbound clients with app.core.http.http_client()/sync_http_client() "
        f"(trust_env=False), not httpx directly: {offenders}"
    )


def test_the_guard_notices_a_direct_construction() -> None:
    assert _direct_constructions("import httpx\nc = httpx.AsyncClient(timeout=3)\n") == [2]
    assert _direct_constructions("from httpx import Client\nc = Client()\n") == [2]
    assert _direct_constructions("from app.core.http import http_client\nc = http_client()\n") == []


@pytest.fixture
def bracketed_no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(k, BAD_NO_PROXY)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")


def test_control_plain_httpx_really_crashes_here(bracketed_no_proxy: None) -> None:
    """If this stops raising, the tests below no longer prove anything."""
    with pytest.raises(httpx.InvalidURL):
        httpx.AsyncClient()


async def test_factories_ignore_the_proxy_environment(bracketed_no_proxy: None) -> None:
    async with http_client(timeout=3) as c:
        assert c.timeout.read == 3
    with sync_http_client(timeout=3):
        pass


async def test_providers_construct_under_a_bracketed_no_proxy(bracketed_no_proxy: None) -> None:
    from app.providers.llm import OllamaProvider
    from app.providers.payments.stripe_gateway import _stripe_client
    from app.providers.translation.ollama import OllamaTranslationProvider
    from app.providers.video import LiveKitProvider

    s = Settings()
    OllamaProvider(s)
    OllamaTranslationProvider(s)
    LiveKitProvider(s)
    _stripe_client("sk_test_" + "x" * 24)
