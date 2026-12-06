"""d94-mcp: Stateless Streamable HTTP MCP 서버 (POST /mcp).

클라이언트의 `Authorization: Bearer d94_...` 를 gateway → d94-query 로 그대로 넘긴다 (client.py).
권한·테넌트·폐기 검증은 d94-query 가 한다. 여기서는 토큰을 보관·검증하지 않는다.
"""

import os

from mcp.server.mcpserver import MCPServer
from starlette.requests import Request
from starlette.responses import JSONResponse

from d94_mcp import cira, docs, workflows
from d94_mcp.client import auth_header

TOOLS = docs.TOOLS + cira.TOOLS


async def _auth_middleware(ctx, call_next):
    request = ctx.request
    header = request.headers.get("authorization") if request is not None else None
    reset = auth_header.set(header)
    try:
        return await call_next(ctx)
    finally:
        auth_header.reset(reset)


mcp = MCPServer("d94", instructions=(
    "d94 DOCS(개인 노트·폴더·Task)와 CIRA(프로젝트·작업 공간·Feature·이슈·댓글·스프린트·보드·마일스톤·버전·위키·"
    "Task Docs) 조회·생성·수정. "
    "워크플로·보드·필드는 작업 공간마다 다르다(space_id 없으면 기본 공간, cira_list_spaces). "
    "id 를 모르면 목록·검색 도구로 먼저 찾는다. 상태 변경은 cira_get_available_transitions → cira_change_issue_status. "
    "DOCS 노트 수정은 docs_get_note 의 version 이 필요하다. 삭제 도구는 없다. "
    "DOCS 초안을 상세 기획으로 만들어 달라는 요청은 대상 노트를 찾은 뒤(후보가 여럿이면 실행 전에 사용자 확인) "
    "workflow_run docs_elaborate_plan 을 부르고, running 이면 workflow_status 를 done/failed 까지 폴링해 결과를 보고한다."), middleware=[_auth_middleware])
for _fn in TOOLS:
    mcp.tool()(_fn)

workflows.register(mcp, TOOLS, auth_header)


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "UP"})


# 원격 MCP 클라이언트(Claude Web 등)의 OAuth 탐색 (RFC 9728). 인가 서버는 d94-query
RESOURCE = os.environ.get("MCP_RESOURCE_URL", "https://api.tongsung.site/mcp")
AUTH_SERVER = os.environ.get("OAUTH_ISSUER", "https://api.tongsung.site")
RESOURCE_METADATA_URL = AUTH_SERVER + "/.well-known/oauth-protected-resource"
SCOPES = ["docs:read", "docs:write", "cira:read", "cira:write", "offline_access"]


async def protected_resource(_: Request) -> JSONResponse:
    return JSONResponse({"resource": RESOURCE, "authorization_servers": [AUTH_SERVER],
                         "scopes_supported": SCOPES, "bearer_methods_supported": ["header"]})


for _path in ("/.well-known/oauth-protected-resource", "/mcp/.well-known/oauth-protected-resource"):
    mcp.custom_route(_path, methods=["GET"])(protected_resource)


def _require_bearer(app):
    """/mcp 에 Bearer 가 없으면 HTTP 401 + WWW-Authenticate (클라이언트가 OAuth 를 시작하는 신호).
    토큰 검증은 여전히 하지 않는다 — 운영에선 Server UMD allowlist, 최종은 d94-query."""

    async def wrapped(scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if not auth.lower().startswith(b"bearer "):
                await JSONResponse({"error": "invalid_token", "error_description": "Bearer token required"},
                                   status_code=401, headers={
                                       "WWW-Authenticate": f'Bearer resource_metadata="{RESOURCE_METADATA_URL}"'})(
                    scope, receive, send)
                return
        await app(scope, receive, send)

    return wrapped


def build_app():
    return _require_bearer(mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0"))


# ponytail: 단일 프로세스(uvicorn workers=1) 전제 — job_store 가 메모리에 있다
app = build_app()
