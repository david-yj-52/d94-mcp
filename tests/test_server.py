"""POST /mcp 전체 경로: 토큰 전달, 오류 매핑, 25초 가드(job_id) — gateway 는 httpx.MockTransport."""

import asyncio
import json

import httpx
import pytest
from starlette.testclient import TestClient

from d94_mcp import client as d94_client
from d94_mcp import server, workflows

TOKEN = "Bearer d94_all_test"
calls: list[httpx.Request] = []


async def gateway(req: httpx.Request) -> httpx.Response:
    calls.append(req)
    if req.url.path == "/tsh/api/v1/projects/P1/issues" and req.method == "POST":
        body = json.loads(req.content)
        return httpx.Response(200, json={"success": True, "data": {"id": "I-" + body["title"]}})
    if req.url.path == "/tsh/api/v1/docs/notes" and req.method == "POST":
        return httpx.Response(403, json={"success": False, "code": "FORBIDDEN", "message": "READ token"})
    if req.url.path == "/tsh/api/v1/docs/tasks":
        await asyncio.sleep(0.3)  # 가드보다 오래 걸리는 워크플로우
        return httpx.Response(200, json={"success": True, "data": [
            {"noteId": "N1", "noteTitle": "회의", "lineNo": 3, "text": "a", "status": "todo"},
            {"noteId": "N2", "noteTitle": "x", "lineNo": 1, "text": "skip", "status": "todo"}]})
    if req.url.path == "/tsh/api/v1/wiki/W1":
        if req.method == "GET":
            return httpx.Response(200, json={"data": {"id": "W1", "title": "old title", "content": "old"}})
        return httpx.Response(200, json={"data": json.loads(req.content)})
    if req.url.path == "/tsh/api/v1/issues/I1/status":
        return httpx.Response(200, json={"data": json.loads(req.content)})
    if req.url.path == "/tsh/api/v1/projects/P1/issues" and req.method == "GET":
        return httpx.Response(200, json={"data": {"content": [{"id": "I1"}], "totalElements": 1, "number": 0,
                                                  "size": 20, "pageable": {"junk": 1}}})
    return httpx.Response(404, json={"success": False, "message": "no route"})


@pytest.fixture
def client(monkeypatch):
    calls.clear()
    monkeypatch.setattr(d94_client, "_http", httpx.AsyncClient(
        base_url="http://gw/tsh/api/v1", transport=httpx.MockTransport(gateway)))
    monkeypatch.setattr(workflows, "SYNC_WAIT", 0.05)
    # session manager 는 1회용 → 테스트마다 새 앱
    app = server.build_app()
    with TestClient(app) as c:
        yield c


def rpc(client, method, params=None, token=TOKEN):
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = token
    r = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                                   "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()


def tool(client, name, args, token=TOKEN):
    res = rpc(client, "tools/call", {"name": name, "arguments": args}, token)["result"]
    text = res["content"][0]["text"] if res["content"] else ""
    if res.get("isError"):
        return True, text
    return False, json.loads(text)


def test_health_and_tools_list(client):
    assert client.get("/health").json() == {"status": "UP"}
    names = {t["name"] for t in rpc(client, "tools/list")["result"]["tools"]}
    assert {"docs_list_notes", "cira_create_issue", "workflow_run", "workflow_status"} <= names


def test_token_passthrough_and_errors(client):
    err, out = tool(client, "cira_create_issue", {"project_id": "P1", "title": "t1"})
    assert not err and out == {"id": "I-t1"}
    assert calls[-1].headers["authorization"] == TOKEN

    err, out = tool(client, "docs_create_note", {"title": "x"})
    assert err and "403" in out and "READ token" in out

    # 토큰 없음 → HTTP 401 + OAuth 탐색 헤더 (gateway 까지 가지 않음)
    r = client.post("/mcp", headers={"Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401 and "resource_metadata=" in r.headers["www-authenticate"]
    assert not any(c.url.path.endswith("/projects") for c in calls)


def test_protected_resource_metadata(client):
    for path in ("/.well-known/oauth-protected-resource", "/mcp/.well-known/oauth-protected-resource"):
        m = client.get(path).json()
        assert m["resource"].endswith("/mcp") and m["authorization_servers"] and "cira:read" in m["scopes_supported"]


def test_workflow_switches_to_job_and_is_owner_scoped(client):
    err, out = tool(client, "workflow_run", {"name": "docs_tasks_to_cira",
                                             "input": {"note_id": "N1", "project_id": "P1"}})
    assert not err and out["status"] == "running"
    job = out["job_id"]

    err, other = tool(client, "workflow_status", {"job_id": job}, token="Bearer d94_all_other")
    assert err and "404" in other

    for _ in range(50):
        err, st = tool(client, "workflow_status", {"job_id": job})
        if st["status"] != "running":
            break
        client.portal.call(asyncio.sleep, 0.05)
    assert st["status"] == "done", st
    assert st["result"]["created"] == [{"lineNo": 3, "issueId": "I-a", "title": "a"}]
    assert all(c.headers["authorization"] == TOKEN for c in calls)  # 백그라운드에서도 같은 토큰


def test_tool_surface_and_no_delete(client):
    names = {t["name"] for t in rpc(client, "tools/list")["result"]["tools"]}
    assert len(names) == len(server.TOOLS) + 2  # + workflow_run/status
    assert not [n for n in names if "delete" in n or "remove" in n]


def test_update_and_paging_shapes(client):
    err, out = tool(client, "cira_update_wiki_page", {"page_id": "W1", "content": "new"})
    assert not err and out == {"title": "old title", "content": "new", "sortOrder": None}  # 제목 보존

    err, out = tool(client, "cira_change_issue_status", {"issue_id": "I1", "status_id": "S2"})
    assert not err and out == {"statusId": "S2"}

    err, out = tool(client, "cira_list_issues", {"project_id": "P1", "status": ["TODO", "DOING"], "limit": 500})
    assert not err and out == {"items": [{"id": "I1"}], "total": 1, "page": 0, "size": 20}
    q = calls[-1].url.params
    assert q.get_list("status") == ["TODO", "DOING"] and q["size"] == "100" and "keyword" not in q


PLAN = "```markdown\n## 개요 및 배경\n초안 확장\n\n## 실행 태스크\n- [ ] API 설계하기\n- [ ] 화면 만들기\n```"


def test_elaborate_plan_overwrites_via_job_and_retries_409(client, monkeypatch):
    puts = []

    async def fake_llm(system, user):
        assert "초안 본문" in user and "모바일 우선" in user
        await asyncio.sleep(0.2)  # SYNC_WAIT 보다 길게 → job_id + workflow_status
        return PLAN

    async def notes(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.url.path != "/tsh/api/v1/docs/notes/N9":
            return httpx.Response(404, json={"message": "no route"})
        if req.method == "GET":  # 두 번째 조회 = 409 뒤 재조회: version 만 올랐고 본문 그대로
            v = 3 if any(c.method == "PUT" for c in calls) else 2
            data = {"id": "N9", "title": "결제", "content": "초안 본문", "version": v}
            return httpx.Response(200, json={"data": data})
        body = json.loads(req.content)
        puts.append(body)
        if body["version"] == 2:
            return httpx.Response(409, json={"message": "version"})
        return httpx.Response(200, json={"data": {"id": "N9", "title": "결제", "version": 4}})

    monkeypatch.setattr(workflows, "llm_chat", fake_llm)
    monkeypatch.setattr(d94_client, "_http", httpx.AsyncClient(base_url="http://gw/tsh/api/v1",
                                                               transport=httpx.MockTransport(notes)))
    err, out = tool(client, "workflow_run", {"name": "docs_elaborate_plan",
                                             "input": {"note_id": "N9", "instruction": "모바일 우선"}})
    assert not err and out["status"] == "running", out
    for _ in range(50):
        err, st = tool(client, "workflow_status", {"job_id": out["job_id"]})
        if st["status"] != "running":
            break
        client.portal.call(asyncio.sleep, 0.05)
    assert st["status"] == "done", st
    r = st["result"]
    assert (r["note_id"], r["updated_version"], r["task_count"]) == ("N9", 4, 2)
    assert [p["version"] for p in puts] == [2, 3] and puts[-1]["content"].startswith("## 개요")  # 펜스 제거


def test_clean_plan_refuses_output_without_tasks():
    with pytest.raises(Exception, match="- \\[ \\]"):
        workflows.clean_plan("<think>x</think>## 개요\n그냥 글")
    assert workflows.clean_plan("<think>x</think>\n- [ ] 하기") == "- [ ] 하기"
