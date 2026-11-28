"""d94-query CIRA·DOCS 엔드포인트 중 MCP 도구가 부르지 않는 것을 찾는다 (docs/api-sync.md).

    python3 scripts/api_coverage.py [--query ../d94-query]

빠진 엔드포인트 = 컨트롤러에 있고, d94_mcp/*.py 의 call("METHOD", "/path") 에 없고, ignore 목록에도 없는 것.
ignore 에 있는데 이제 MCP 가 부르거나 컨트롤러에서 사라진 줄은 "정리할 ignore" 로 알려 준다.
빠진 게 있으면 종료 코드 1. 표준 라이브러리만.
"""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER_DIR = "src/main/java/tsh/d94/query/interfaces/controller"
AREAS = ("cira", "docs")

_CLASS_PREFIX = re.compile(r'@RequestMapping\(\s*(?:value\s*=\s*|path\s*=\s*)?"([^"]*)"')
_METHOD = re.compile(r'@(Get|Post|Put|Delete|Patch)Mapping(?:\(\s*(?:value\s*=\s*|path\s*=\s*)?"([^"]*)")?')
_CALL = re.compile(r'call\(\s*"(\w+)"\s*,\s*f?"([^"]+)"')


def norm(path: str) -> str:
    """/api/v1 접두어 제거, {변수}·{식} → {} — 컨트롤러와 MCP 의 변수 이름이 달라도 같은 경로로 본다."""
    path = re.sub(r"\{[^}]*\}", "{}", path.removeprefix("/api/v1"))
    return path.rstrip("/") or "/"


def controller_endpoints(controllers: Path, areas=AREAS) -> set[tuple[str, str]]:
    found = set()
    for area in areas:
        for f in sorted((controllers / area).glob("*.java")):
            src = f.read_text(encoding="utf-8")
            head = src.split(" class ", 1)[0]  # 클래스 선언 전의 @RequestMapping 만 접두어
            m = _CLASS_PREFIX.search(head)
            prefix = m.group(1) if m else ""
            for verb, sub in _METHOD.findall(src):
                found.add((verb.upper(), norm(prefix + (sub or ""))))
    return found


def mcp_endpoints(pkg: Path) -> set[tuple[str, str]]:
    return {(verb.upper(), norm(path)) for f in pkg.glob("*.py") for verb, path in _CALL.findall(f.read_text())}


def read_ignore(path: Path) -> set[tuple[str, str]]:
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            verb, p = line.split(None, 1)
            out.add((verb.upper(), norm(p.strip())))
    return out


def compare(controllers: Path, pkg: Path, ignore: Path, areas=AREAS):
    api, mcp, skip = controller_endpoints(controllers, areas), mcp_endpoints(pkg), read_ignore(ignore)
    missing = sorted(api - mcp - skip)
    stale = sorted(skip & mcp | (skip - api))
    return missing, stale


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--query", type=Path, default=ROOT.parent / "d94-query", help="d94-query 저장소 경로")
    a = ap.parse_args()
    controllers = a.query / CONTROLLER_DIR
    if not controllers.is_dir():
        sys.exit(f"컨트롤러 폴더가 없습니다: {controllers} (--query 로 d94-query 경로 지정, 최신 main 으로 맞춘 뒤)")
    missing, stale = compare(controllers, ROOT / "d94_mcp", ROOT / "scripts/api_coverage_ignore.txt")
    for verb, p in missing:
        print(f"빠짐   {verb:6} {p}")
    for verb, p in stale:
        print(f"정리   {verb:6} {p}   (ignore 에서 지우세요 — MCP 가 이미 부르거나 API 가 없어짐)")
    print(f"MCP 미반영 {len(missing)}개, 정리할 ignore {len(stale)}개")
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()
