"""Turnstile 网页验证：initData 签名、核验接口、验证通过后补发消息。"""

import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest
from aiohttp.test_utils import TestClient, TestServer

from config import config
from services import turnstile_web

BOT_TOKEN = "123456:TEST-token"


def _init_data(user_id=42, auth_date=None, token=BOT_TOKEN, tamper=False):
    fields = {
        "auth_date": str(int(auth_date if auth_date is not None else time.time())),
        "query_id": "AAH-test",
        "user": json.dumps({"id": user_id, "first_name": "测试"}, ensure_ascii=False),
    }
    check_string = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if tamper:
        fields["user"] = json.dumps({"id": 999, "first_name": "x"})
    return urlencode(fields)


def test_valid_init_data_returns_user():
    user = turnstile_web.validate_init_data(_init_data(), BOT_TOKEN)
    assert user["id"] == 42


@pytest.mark.parametrize(
    "init_data",
    [
        _init_data(tamper=True),
        _init_data(token="999:other-bot"),
        _init_data(auth_date=time.time() - 7200),
        "",
        "not a query string",
        "user=%7B%22id%22%3A42%7D",
    ],
)
def test_invalid_init_data_is_rejected(init_data):
    assert turnstile_web.validate_init_data(init_data, BOT_TOKEN) is None


@pytest.fixture
def web_config(monkeypatch):
    monkeypatch.setattr(config, "BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setattr(config, "TURNSTILE_SITE_KEY", "0x4AAA-site")
    monkeypatch.setattr(config, "TURNSTILE_SECRET_KEY", "0x4AAA-secret")
    monkeypatch.setattr(config, "VERIFY_WEBAPP_URL", "https://verify.example.com/")


async def _client(complete):
    client = TestClient(TestServer(turnstile_web.build_app(object(), complete)))
    await client.start_server()
    return client


@pytest.mark.asyncio
async def test_page_embeds_site_key(web_config):
    client = await _client(AsyncMock())
    try:
        response = await client.get("/")
        body = await response.text()
    finally:
        await client.close()
    assert response.status == 200
    assert '"0x4AAA-site"' in body
    assert "challenges.cloudflare.com/turnstile" in body


@pytest.mark.asyncio
async def test_api_verifies_both_signature_and_turnstile(monkeypatch, web_config):
    verify = AsyncMock(return_value=True)
    monkeypatch.setattr(turnstile_web, "verify_turnstile_token", verify)
    complete = AsyncMock(return_value="ok")
    client = await _client(complete)
    try:
        response = await client.post(
            "/api/verify",
            json={"init_data": _init_data(), "token": "cf-token"},
            headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"},
        )
        data = await response.json()
    finally:
        await client.close()

    assert data["ok"] is True
    verify.assert_awaited_once_with("cf-token", "203.0.113.9")
    assert complete.await_args.args[1] == 42


@pytest.mark.asyncio
async def test_api_rejects_forged_identity_without_calling_cloudflare(monkeypatch, web_config):
    verify = AsyncMock(return_value=True)
    monkeypatch.setattr(turnstile_web, "verify_turnstile_token", verify)
    complete = AsyncMock()
    client = await _client(complete)
    try:
        response = await client.post(
            "/api/verify", json={"init_data": _init_data(tamper=True), "token": "t"}
        )
    finally:
        await client.close()

    assert response.status == 403
    verify.assert_not_awaited()
    complete.assert_not_awaited()


@pytest.mark.asyncio
async def test_api_rejects_failed_turnstile(monkeypatch, web_config):
    monkeypatch.setattr(turnstile_web, "verify_turnstile_token", AsyncMock(return_value=False))
    complete = AsyncMock()
    client = await _client(complete)
    try:
        response = await client.post(
            "/api/verify", json={"init_data": _init_data(), "token": "bad"}
        )
    finally:
        await client.close()

    assert response.status == 403
    complete.assert_not_awaited()


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"success": True, "action": "tg_verify"}, True),
        ({"success": True}, True),
        ({"success": True, "action": "other"}, False),
        ({"success": False, "error-codes": ["invalid-input-response"]}, False),
    ],
)
async def test_siteverify_result_handling(web_config, payload, expected):
    client = SimpleNamespace(post=AsyncMock(return_value=_FakeResponse(payload)))
    assert await turnstile_web.verify_turnstile_token("tok", "1.2.3.4", client=client) is expected
    sent = client.post.await_args.kwargs["data"]
    assert sent == {"secret": "0x4AAA-secret", "response": "tok", "remoteip": "1.2.3.4"}


@pytest.mark.asyncio
async def test_siteverify_skips_empty_token(web_config):
    client = SimpleNamespace(post=AsyncMock())
    assert await turnstile_web.verify_turnstile_token("", None, client=client) is False
    client.post.assert_not_awaited()
