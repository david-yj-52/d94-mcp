"""LangChain 워크플로우 + 25초 가드 비동기 job.

MCP 도구 함수를 그대로 LangChain StructuredTool 로 감싸 재사용한다 (스키마는 함수 시그니처 하나).
SYNC_WAIT 안에 끝나면 결과를, 넘으면 job_id 를 돌려주고 백그라운드에서 계속 실행한다.
"""

import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from contextvars import ContextVar
from typing import Any

import httpx
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.tools import StructuredTool
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from d94_mcp.client import GATEWAY_URL

SYNC_WAIT = float(os.environ.get("D94_WORKFLOW_SYNC_SECONDS", "25"))
JOB_TTL = 3600

# Ollama 호환 /api/chat. 기본은 gateway /llm (Jetson qwen3:4b, X-LLM-Token 필요)
LLM_URL = os.environ.get("D94_LLM_URL", f"{GATEWAY_URL}/llm")
LLM_TOKEN = os.environ.get("D94_LLM_TOKEN", "")
LLM_MODEL = os.environ.get("D94_LLM_MODEL", "qwen3:4b")
LLM_CTX = int(os.environ.get("D94_LLM_CTX", "12288"))
LLM_MAX_TOKENS = int(os.environ.get("D94_LLM_MAX_TOKENS", "8192"))  # 추론(thinking) 토큰 포함
# qwen3:4b(thinking 빌드)는 think=false·/no_think 를 무시하고 본문에 추론을 섞는다 → think=true 로 분리.
# 추론 없는 모델(예: qwen3:4b-instruct-2507)로 바꾸면 D94_LLM_THINK=0 (더 빠름)
LLM_THINK = os.environ.get("D94_LLM_THINK", "1") == "1"

PLAN_SYSTEM = """너는 시니어 기획자다. 사용자의 DOCS 초안을 실행 가능한 상세 기획서로 확장한다.
규칙:
- 한국어 Markdown 본문만 출력한다 (코드펜스로 감싸지 말 것, 머리말·맺음말 없음).
- 초안의 의도·고유명사·결정사항은 보존하고, 모르는 사실은 지어내지 말고 '확인 필요'로 표시한다.
- 아래 섹션을 이 순서로 쓴다:
  ## 개요 및 배경
  ## 핵심 목표 및 성공 지표
  ## 상세 기능 요구사항  (사용자 플로우 포함)
  ## 예외 및 엣지 케이스
  ## 실행 태스크
- '실행 태스크'는 한 줄에 하나씩 `- [ ] 할 일` 형식으로만 쓴다 (5~15개, 동사로 끝나는 구체적 작업)."""

_THINK = re.compile(r"<think>.*?</think>", re.S)
_FENCE = re.compile(r"^```(?:markdown|md)?\s*\n(.*)\n```\s*$", re.S)


async def llm_chat(system: str, user: str) -> str:
    """Ollama /api/chat 스트리밍 (gateway 300s 응답 타임아웃을 첫 바이트로 넘긴다)."""
    body = {"model": LLM_MODEL, "stream": True, "think": LLM_THINK,
            "options": {"num_ctx": LLM_CTX, "num_predict": LLM_MAX_TOKENS, "temperature": 0.3},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    headers = {"X-LLM-Token": LLM_TOKEN} if LLM_TOKEN else {}
    out: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, read=300)) as http:
            async with http.stream("POST", f"{LLM_URL}/api/chat", json=body, headers=headers) as r:
                if r.status_code >= 400:
                    raise ToolError(f"LLM {r.status_code}: {(await r.aread())[:200]!r}")
                async for line in r.aiter_lines():
                    if line.strip():
                        out.append(json.loads(line).get("message", {}).get("content", ""))
    except httpx.HTTPError as e:
        raise ToolError(f"LLM 연결 실패 ({LLM_URL}): {type(e).__name__}") from e
    return "".join(out)


def clean_plan(text: str) -> str:
    """<think>·코드펜스 제거. 실행 태스크(- [ ])가 없으면 문서를 덮어쓰지 않도록 실패."""
    text = _THINK.sub("", text).strip()
    m = _FENCE.match(text)
    text = (m.group(1) if m else text).strip()
    if not re.search(r"^\s*- \[ \] \S", text, re.M):
        raise ToolError("LLM 출력에 '- [ ]' 실행 태스크가 없어 문서를 수정하지 않았습니다 (다시 실행하세요)")
    return text


def plan_prompt(note: dict, instruction: str | None, context: str) -> str:
    parts = [f"# 문서 제목\n{note['title']}", f"# 초안\n{note.get('content') or '(비어 있음)'}"]
    if context:
        parts.append(f"# 프로젝트 맥락 (참고용, CIRA)\n{context}")
    if instruction:
        parts.append(f"# 기획 지시사항\n{instruction}")
    return "\n\n".join(parts)

# ponytail: 메모리 job 저장소 — 재시작하면 사라지고 workers=1 전제. 여러 프로세스면 Redis 로
_jobs: dict[str, dict[str, Any]] = {}


def _gc() -> None:
    now = time.monotonic()
    for jid in [j for j, v in _jobs.items() if v["task"].done() and now - v["at"] > JOB_TTL]:
        del _jobs[jid]


def build_workflows(tools: dict[str, StructuredTool]) -> dict[str, Runnable]:
    async def open_tasks_of_note(inp: dict) -> dict:
        tasks = await tools["docs_list_tasks"].ainvoke({"status": inp.get("status", "todo"), "limit": 100})
        return {**inp, "tasks": [t for t in tasks if t["noteId"] == inp["note_id"]]}

    async def create_issues(inp: dict) -> dict:
        created = []
        for t in inp["tasks"]:
            issue = await tools["cira_create_issue"].ainvoke({
                "project_id": inp["project_id"], "title": t["text"],
                "content": f"DOCS 노트 '{t['noteTitle']}' {t['lineNo']}번 줄에서 생성"})
            created.append({"lineNo": t["lineNo"], "issueId": issue.get("id"), "title": t["text"]})
        return {"note_id": inp["note_id"], "created": created}

    async def read_draft(inp: dict) -> dict:
        mode = inp.get("mode") or "overwrite"
        if mode not in ("overwrite", "derive"):
            raise ToolError(f"mode 는 overwrite|derive: {mode}")
        note = await tools["docs_get_note"].ainvoke({"note_id": inp["note_id"]})
        context = ""
        if inp.get("project_id"):
            issues = await tools["cira_list_issues"].ainvoke({"project_id": inp["project_id"], "limit": 30})
            wiki = await tools["cira_list_wiki_pages"].ainvoke({"project_id": inp["project_id"]})
            # ponytail: 제목만 (작은 LLM 컨텍스트). 본문이 필요해지면 관련 위키만 cira_get_wiki_page
            context = "\n".join([f"- 이슈 {i.get('issueKey') or ''} {i.get('title')} [{i.get('status') or ''}]"
                                 for i in issues.get("items", [])]
                                + [f"- 위키 {w.get('title')}" for w in _flatten(wiki)])
        return {**inp, "mode": mode, "note": note, "context": context}

    async def generate(inp: dict) -> dict:
        raw = await llm_chat(PLAN_SYSTEM, plan_prompt(inp["note"], inp.get("instruction"), inp["context"]))
        return {**inp, "plan": clean_plan(raw)}

    async def write_back(inp: dict) -> dict:
        note, plan = inp["note"], inp["plan"]
        if inp["mode"] == "derive":
            new = await tools["docs_derive_note"].ainvoke(
                {"note_id": note["id"], "title": f"{note['title']} - 상세 기획"})
            target, base, version = new["id"], new.get("content") or "", new["version"]
        else:
            target, base, version = note["id"], "", note["version"]
        try:
            saved = await tools["docs_update_note"].ainvoke(
                {"note_id": target, "version": version, "content": base + plan})
        except ToolError as e:
            if not str(e).startswith("409"):
                raise
            # 기획하는 동안 누가 고쳤다: 본문이 그대로면(제목 등만 변경) 최신 version 으로 재시도, 아니면 덮지 않는다
            latest = await tools["docs_get_note"].ainvoke({"note_id": target})
            if inp["mode"] == "derive" or latest.get("content") != note.get("content"):
                raise ToolError(f"409 기획 중 '{latest['title']}' 본문이 수정되어 덮어쓰지 않았습니다. "
                                "다시 실행하거나 mode=derive 로 별도 노트에 만드세요") from e
            saved = await tools["docs_update_note"].ainvoke(
                {"note_id": target, "version": latest["version"], "content": plan})
        tasks = len(re.findall(r"^\s*- \[ \] ", plan, re.M))
        return {"status": "done", "note_id": saved["id"], "source_note_id": note["id"], "mode": inp["mode"],
                "title": saved["title"], "updated_version": saved["version"], "task_count": tasks,
                "summary": f"'{note['title']}' 상세 기획 {len(plan)}자, 실행 태스크 {tasks}개 반영"}

    return {
        # input: {note_id, project_id, status?=todo} — 노트의 체크박스 Task 를 CIRA 이슈로 일괄 생성
        "docs_tasks_to_cira": RunnableLambda(open_tasks_of_note) | RunnableLambda(create_issues),
        # input: {note_id, project_id?, instruction?, mode?=overwrite|derive} — 초안 → 상세 기획서로 DOCS 갱신
        "docs_elaborate_plan": RunnableLambda(read_draft) | RunnableLambda(generate) | RunnableLambda(write_back),
    }


def _flatten(pages: list[dict] | None) -> list[dict]:
    out = []
    for p in pages or []:
        out.append(p)
        out.extend(_flatten(p.get("children")))
    return out


def register(mcp: MCPServer, tool_fns: list, auth_header: ContextVar) -> None:
    tools = {f.__name__: StructuredTool.from_function(coroutine=f) for f in tool_fns}
    workflows = build_workflows(tools)

    def owner() -> str:
        return hashlib.sha256((auth_header.get() or "").encode()).hexdigest()

    @mcp.tool()
    async def workflow_run(name: str, input: dict) -> dict:
        """LangChain 워크플로우 실행. 25초 안에 끝나면 {status:done,result}, 넘으면 {status:running,job_id}
        → workflow_status 로 조회(running 이면 몇 초 뒤 다시). DOCS·CIRA 둘 다 부르므로 전역(all) 토큰이 필요.
        워크플로우:
        - docs_tasks_to_cira {note_id, project_id, status?=todo}: 노트의 `- [ ]` Task 를 CIRA 이슈로 일괄 생성.
        - docs_elaborate_plan {note_id, project_id?, instruction?, mode?=overwrite|derive}: DOCS 초안을 AI 가
          상세 기획서(개요·목표/지표·기능 요구사항·엣지 케이스·`- [ ]` 실행 태스크)로 확장해 노트를 갱신
          (overwrite, 이전 본문은 docs_list_note_versions 에 남음) 하거나 파생 노트에 쓴다(derive). 수 분 걸린다.
          결과 {note_id, updated_version, task_count, summary}. 대상 노트는 먼저 docs_get_note_by_title·
          docs_list_notes 로 찾고, 후보가 여럿이거나 프로젝트가 불명확하면 실행 전에 사용자에게 확인한다."""
        wf = workflows.get(name)
        if wf is None:
            raise ToolError(f"알 수 없는 워크플로우: {name} (가능: {', '.join(workflows)})")
        _gc()
        task = asyncio.create_task(wf.ainvoke(input))  # 컨텍스트(토큰) 복사됨
        try:
            return {"status": "done", "result": await asyncio.wait_for(asyncio.shield(task), SYNC_WAIT)}
        except TimeoutError:
            job_id = uuid.uuid4().hex
            _jobs[job_id] = {"task": task, "owner": owner(), "at": time.monotonic()}
            return {"status": "running", "job_id": job_id}

    @mcp.tool()
    async def workflow_status(job_id: str) -> dict:
        """workflow_run 이 돌려준 job_id 의 상태·결과."""
        job = _jobs.get(job_id)
        if job is None or job["owner"] != owner():  # 남의 job 은 없는 것과 같다
            raise ToolError(f"404 job 없음: {job_id}")
        task: asyncio.Task = job["task"]
        if not task.done():
            return {"status": "running", "job_id": job_id}
        if task.exception():
            return {"status": "failed", "job_id": job_id, "error": str(task.exception())}
        return {"status": "done", "job_id": job_id, "result": task.result()}
