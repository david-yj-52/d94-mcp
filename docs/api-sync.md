# d94-query API 변경 → MCP 도구 반영 절차

d94-mcp 도구는 d94-query REST API(`/api/v1`) 를 그대로 부르는 얇은 층이다. API 가 바뀌어도 MCP 는 저절로 따라가지 않는다 — 이 문서대로 같이 바꾼다.

## 1. 언제

| d94-query 변경 | MCP 에서 할 일 |
|---|---|
| CIRA·DOCS 컨트롤러에 엔드포인트 추가 | 도구 추가, 또는 `scripts/api_coverage_ignore.txt` 의 맞는 묶음에 이유와 함께 등록 |
| 요청·응답 DTO 에 필드 추가·이름 변경 (`spaceId` 같은) | 해당 도구의 인자·본문·docstring 갱신 |
| 쿼리 파라미터 추가 (`?spaceId=` 같은) | 해당 목록 도구에 인자 추가 |
| 엔드포인트 삭제·경로 변경 | 도구 삭제·수정, ignore 의 낡은 줄 정리 |
| 개념이 바뀜 (예: 프로젝트 타입 → 작업 공간 프리셋) | 도구 docstring·`server.py` instructions 문구 |

삭제 도구와 관리 기능(워크플로·필드·보드 구조·자동화·멤버 권한 편집)은 두지 않는다 — README "제약".

## 2. 빠진 것 찾기 — `scripts/api_coverage.py`

```bash
cd ../d94-query && git fetch && git checkout main && git pull   # 비교 대상은 최신 main
cd ../d94-mcp && python3 scripts/api_coverage.py                 # 기본 --query ../d94-query
```

- `빠짐 METHOD /경로` — 컨트롤러(`interfaces/controller/{cira,docs}`)에 있는데 MCP 의 `call("METHOD", "/경로")` 에도, ignore 에도 없다. → 도구를 만들거나 ignore 에 넣는다.
- `정리 METHOD /경로` — ignore 에 있는데 MCP 가 이미 부르거나 API 가 사라졌다. → ignore 에서 지운다.
- 빠진 게 있으면 종료 코드 1.
- 한계: 엔드포인트 **존재**만 본다. 기존 엔드포인트에 필드·파라미터가 추가된 것은 못 잡는다 → §3 의 DTO diff 로 확인.

## 3. 바뀐 필드 찾기

마지막으로 MCP 를 맞춘 d94-query 커밋 이후의 컨트롤러·DTO 변경을 본다:

```bash
cd ../d94-query
git log --oneline <마지막 반영 커밋>..origin/main -- \
  src/main/java/tsh/d94/query/interfaces/controller/{cira,docs} \
  src/main/java/tsh/d94/query/apService/{cira,docs}
git diff <마지막 반영 커밋>..origin/main -- 'src/main/java/tsh/d94/query/apService/cira/dto/*Request.java'
```

마지막 반영 커밋은 아래 §6 기록에 남긴다.

## 4. 도구 쓰는 규칙

- 위치: CIRA → `d94_mcp/cira.py`, DOCS → `d94_mcp/docs.py`, 파일 끝 `TOOLS` 에 추가해야 등록된다.
- 이름 `cira_<동사>_<대상>` / `docs_<동사>_<대상>`, 인자는 snake_case, 본문·쿼리 키는 백엔드 이름 그대로(camelCase).
- 선택 인자는 `None` 기본값 — `call()` 이 쿼리의 None 은 빼고, 본문의 None 은 "바꾸지 않음" 으로 백엔드가 처리한다.
- docstring 이 AI 가 보는 설명이다: 무엇을 돌려주는지, 다른 도구와 이어지는 법(`id` 는 어느 도구에서), 기본값(예: space_id 없으면 기본 공간)을 한두 줄로.
- 목록이 클 수 있으면 `page()`/`cap()` 로 100건 상한.
- 후보 묶음의 API 를 도구로 만들면 ignore 의 그 줄을 지운다 (`정리` 로도 알려 준다).

## 5. 확인과 배포

```bash
.venv/bin/pytest -q && .venv/bin/ruff check .
python3 scripts/api_coverage.py            # MCP 미반영 0개
```

1. 테스트: 도구가 보내는 경로·쿼리·본문을 `tests/conftest.py` 의 `gw` 로 확인 (`tests/test_cira_spaces.py` 예시).
2. `main` 에 머지 → `deploy` 에 머지·push → GitHub Actions 가 테스트 후 GHCR `latest` 발행.
3. delap: `cd ~/data/app/mcp && docker compose pull && docker compose up -d` — **이걸 해야 운영 MCP 에 반영된다** (GHCR 발행 ≠ 배포).
4. 확인: `python3 setup/setup_mcp.py --dry-run` 이 서버의 도구 목록을 보여 준다(토큰 필요). AI 도구는 재시작해야 새 도구 목록을 읽는다.
5. README 의 도구 개수·파일 표, 이 문서 §6 기록을 갱신.

## 6. 반영 기록

| 날짜 | d94-query 기준 커밋 | 내용 |
|---|---|---|
| 2026-11-25 | (fcdf163 시점) | DOCS·CIRA 도구 14 → 62개 |
| 2026-11-28 | `3796dbf` (origin/main) | 작업 공간(Space)·프리셋·Feature 트리·Task 의 spaceId/featureScope/featureId/customFields·보드·상태 spaceId·프로젝트 생성 시 공간 구성(V650~V670), Task ↔ Docs·DOCS 다중 vault(V620). 62 → 73개 (DOCS 20·CIRA 53), `scripts/api_coverage.py` 도입 |
