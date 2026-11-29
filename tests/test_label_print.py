"""Tests for forwarding rendered labels to a label printer bridge."""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from spoolman import env
from spoolman.api.v1 import label_print

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
BRIDGE = "http://labels:8080/spoolman/print"


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(label_print.router)
    return application


class Bridge:
    """A fake label printer bridge: records what it receives and answers with ``reply``."""

    def __init__(self) -> None:
        """Answer 200 until a test sets ``reply``."""
        self.requests: list[httpx.Request] = []
        self.reply: httpx.Response | Exception = httpx.Response(200, json={"sent": True})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Handle one request sent through the MockTransport."""
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> Bridge:
    """Point SPOOLMAN_LABEL_PRINT_URL at a fake bridge served through httpx's MockTransport."""
    fake = Bridge()

    real_client = httpx.AsyncClient

    def client_factory(**kwargs: object) -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(fake), **kwargs)

    monkeypatch.setattr(label_print.httpx, "AsyncClient", client_factory)
    monkeypatch.setenv("SPOOLMAN_LABEL_PRINT_URL", BRIDGE)
    return fake


def post(app: FastAPI, body: bytes = PNG, content_type: str = "image/png") -> httpx.Response:
    with TestClient(app) as client:
        return client.post("/print/label", content=body, headers={"Content-Type": content_type})


def test_env_unset(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SPOOLMAN_LABEL_PRINT_URL", raising=False)
    assert env.get_label_print_url() is None
    monkeypatch.setenv("SPOOLMAN_LABEL_PRINT_URL", "  ")
    assert env.get_label_print_url() is None


def test_env_valid(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SPOOLMAN_LABEL_PRINT_URL", f" {BRIDGE} ")
    assert env.get_label_print_url() == BRIDGE


@pytest.mark.parametrize("raw", ["labels:8080/print", "ftp://labels/print", "http://"])
def test_env_invalid(monkeypatch: pytest.MonkeyPatch, raw: str):
    monkeypatch.setenv("SPOOLMAN_LABEL_PRINT_URL", raw)
    with pytest.raises(ValueError, match="SPOOLMAN_LABEL_PRINT_URL"):
        env.get_label_print_url()


def test_not_configured(app: FastAPI, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SPOOLMAN_LABEL_PRINT_URL", raising=False)
    assert post(app).status_code == 404


def test_forwards_png(app: FastAPI, bridge: Bridge):
    response = post(app)
    assert response.status_code == 200
    assert len(bridge.requests) == 1
    assert str(bridge.requests[0].url) == BRIDGE
    assert bridge.requests[0].headers["content-type"] == "image/png"
    assert bridge.requests[0].content == PNG


def test_rejects_wrong_content_type(app: FastAPI, bridge: Bridge):
    assert post(app, content_type="application/json").status_code == 415
    assert bridge.requests == []


def test_rejects_non_png(app: FastAPI, bridge: Bridge):
    assert post(app, body=b"^XA^FDhello^FS^XZ").status_code == 422
    assert bridge.requests == []


def test_rejects_oversized(app: FastAPI, bridge: Bridge):
    assert post(app, body=PNG + b"\x00" * label_print.MAX_LABEL_BYTES).status_code == 413
    assert bridge.requests == []


def test_passes_through_client_errors(app: FastAPI, bridge: Bridge):
    bridge.reply = httpx.Response(409, json={"error": "Loaded stock is 4 x 6; this label needs 2 x 1"})
    response = post(app)
    assert response.status_code == 409
    assert response.json() == {"message": "Loaded stock is 4 x 6; this label needs 2 x 1"}


def test_server_errors_are_bad_gateway(app: FastAPI, bridge: Bridge):
    bridge.reply = httpx.Response(503, text="Printing is disabled")
    response = post(app)
    assert response.status_code == 502
    assert "Printing is disabled" in response.json()["message"]


def test_unreachable_bridge(app: FastAPI, bridge: Bridge):
    bridge.reply = httpx.ConnectError("connection refused")
    response = post(app)
    assert response.status_code == 502
    assert response.json() == {"message": "Could not reach the label printer."}
