"""Tests for the request body size cap."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.request_limits import BodySizeLimitMiddleware

app = FastAPI()
app.add_middleware(BodySizeLimitMiddleware, max_bytes=100)


@app.post("/echo")
async def echo(body: dict) -> dict:
    return body


def test_small_bodies_pass_and_large_ones_get_413_even_when_chunked():
    client = TestClient(app)

    assert client.post("/echo", json={"a": 1}).status_code == 200
    assert client.post("/echo", json={"a": "x" * 200}).status_code == 413
    chunked = client.post("/echo", content=iter([b'{"a": "' + b"x" * 200 + b'"}']))
    assert chunked.status_code == 413
