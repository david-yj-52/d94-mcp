"""도구 함수 단위 테스트용 가짜 gateway — 보낸 요청을 모아 (method, path, params, body) 로 돌려준다."""

import asyncio
import json

import httpx
import pytest

from d94_mcp import client as d94_client


@pytest.fixture
def gw(monkeypatch):
    sent: list[httpx.Request] = []

    async def gateway(req: httpx.Request) -> httpx.Response:
        sent.append(req)
        return httpx.Response(200, json={"success": True, "data": []})

    monkeypatch.setattr(d94_client, "_http", httpx.AsyncClient(
        base_url="http://gw/tsh/api/v1", transport=httpx.MockTransport(gateway)))
    token = d94_client.auth_header.set("Bearer d94_test")

    def run(coro):
        asyncio.run(coro)
        req = sent[-1]
        body = json.loads(req.content) if req.content else None
        return req.method, req.url.path.removeprefix("/tsh/api/v1"), dict(req.url.params.multi_items()), body

    yield run
    d94_client.auth_header.reset(token)
