"""scripts/api_coverage.py — d94-query 컨트롤러 엔드포인트 중 MCP 가 안 부르는 것 찾기."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("api_coverage", Path(__file__).parents[1] / "scripts/api_coverage.py")
cov = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cov)

CONTROLLER = '''
@RestController
@RequestMapping("/api/v1")
public class SpaceController {
    @GetMapping("/projects/{projectId}/spaces")
    public ApiResponse<List<Space>> list(@PathVariable String projectId) {}
    @PostMapping(value = "/projects/{projectId}/spaces", consumes = "application/json")
    public ApiResponse<Space> create() {}
    @DeleteMapping("/spaces/{spaceId}")
    public ApiResponse<Void> delete() {}
}
'''
MCP = '''
async def cira_list_spaces(project_id):
    return await call("GET", f"/projects/{project_id}/spaces")
'''


def test_reports_missing_and_respects_ignore(tmp_path):
    (tmp_path / "ctl/cira").mkdir(parents=True)
    (tmp_path / "ctl/cira/SpaceController.java").write_text(CONTROLLER)
    (tmp_path / "mcp").mkdir()
    (tmp_path / "mcp/cira.py").write_text(MCP)
    ignore = tmp_path / "ignore.txt"
    ignore.write_text("DELETE /spaces/{spaceId}   # 삭제 도구는 두지 않는다\nGET /gone/{x}  # 사라진 API\n")

    missing, stale = cov.compare(tmp_path / "ctl", tmp_path / "mcp", ignore, areas=("cira",))
    assert missing == [("POST", "/projects/{}/spaces")]
    assert stale == [("GET", "/gone/{}")]
