"""CIRA 작업 공간(Space)·Feature·Task↔Docs 도구가 d94-query 에 보내는 경로·쿼리·본문 (V620~V680)."""

from d94_mcp import cira


def test_spaces(gw):
    assert gw(cira.cira_list_spaces("P1"))[:2] == ("GET", "/projects/P1/spaces")
    assert gw(cira.cira_get_space("S1"))[:2] == ("GET", "/spaces/S1")
    m, path, _, body = gw(cira.cira_create_space("P1", "HW팀", key="HW", preset_type_id="T1"))
    assert (m, path) == ("POST", "/projects/P1/spaces")
    assert body["name"] == "HW팀" and body["key"] == "HW" and body["presetTypeId"] == "T1"
    m, path, _, body = gw(cira.cira_update_space("S1", description="하드웨어"))
    assert (m, path, body["description"]) == ("PUT", "/spaces/S1", "하드웨어")


def test_features(gw):
    assert gw(cira.cira_list_features("P1", space_id="S1"))[:3] == ("GET", "/projects/P1/features", {"spaceId": "S1"})
    assert gw(cira.cira_list_features("P1"))[2] == {}


def test_issue_space_feature_fields(gw):
    _, _, _, body = gw(cira.cira_create_issue("P1", "t", space_id="S1", feature_scope="UNIT", feature_id="F1",
                                               custom_fields={"cf:1": 3}))
    assert body["spaceId"] == "S1" and body["featureScope"] == "UNIT" and body["featureId"] == "F1"
    assert body["customFields"] == {"cf:1": 3}
    _, _, _, body = gw(cira.cira_update_issue("I1", feature_id="F2", custom_fields={"cf:1": None}))
    assert body["featureId"] == "F2" and body["customFields"] == {"cf:1": None}
    _, path, params, _ = gw(cira.cira_list_issues("P1", space_id="S1", feature_id="F1"))
    assert params["spaceId"] == "S1" and params["featureId"] == "F1"


def test_space_scoped_lists(gw):
    assert gw(cira.cira_list_boards("P1", space_id="S1"))[2] == {"spaceId": "S1"}
    assert gw(cira.cira_list_statuses("P1", space_id="S1"))[2] == {"spaceId": "S1"}


def test_project_presets_and_spaces(gw):
    _, _, _, body = gw(cira.cira_create_project("HW", "하드웨어", preset_type_id="T1",
                                                 spaces=[{"name": "SW"}, {"name": "HW", "presetTypeId": "T2"}]))
    assert body["presetTypeId"] == "T1" and body["spaces"][1]["presetTypeId"] == "T2"
    assert "projectTypeId" not in body
    _, _, _, body = gw(cira.cira_update_project("P1", name="새 이름"))
    assert body == {"name": "새 이름", "description": None}


def test_issue_docs(gw):
    assert gw(cira.cira_get_issue_docs("P1", "I1"))[:2] == ("GET", "/projects/P1/issues/I1/docs")
    assert gw(cira.cira_ensure_issue_main_doc("P1", "I1"))[:2] == ("POST", "/projects/P1/issues/I1/docs")
    m, path, _, body = gw(cira.cira_derive_issue_doc("P1", "I1", "설계서", rule_id="R1"))
    assert (m, path) == ("POST", "/projects/P1/issues/I1/docs/derive")
    assert body["title"] == "설계서" and body["ruleId"] == "R1"
    m, path, _, body = gw(cira.cira_promote_note_to_issue("P1", "N1", space_id="S1"))
    assert (m, path, body["spaceId"]) == ("POST", "/projects/P1/docs/notes/N1/promote-to-cira", "S1")


def test_new_tools_registered():
    names = {f.__name__ for f in cira.TOOLS}
    assert {"cira_list_spaces", "cira_get_space", "cira_create_space", "cira_update_space", "cira_list_features",
            "cira_get_issue_docs", "cira_ensure_issue_main_doc", "cira_derive_issue_doc",
            "cira_promote_note_to_issue"} <= names


def test_space_presets(gw):
    assert gw(cira.cira_list_space_presets())[:2] == ("GET", "/cira/project-types")
    assert cira.cira_list_space_presets in cira.TOOLS


def test_preset_sync_feature_spaces_overview(gw):
    assert gw(cira.cira_sync_space_preset("S1"))[:2] == ("POST", "/spaces/S1/sync-preset")
    m, path, _, body = gw(cira.cira_map_feature_spaces("P1", "F1", ["S1", "S2"]))
    assert (m, path, body) == ("PUT", "/projects/P1/features/F1/spaces", {"spaceIds": ["S1", "S2"]})
    assert gw(cira.cira_get_project_overview("P1"))[:2] == ("GET", "/projects/P1/overview")
    _, _, _, body = gw(cira.cira_create_issue("P1", "펌프", feature_scope="COMMON", space_ids=["S1"]))
    assert body["spaceIds"] == ["S1"]
    assert {cira.cira_sync_space_preset, cira.cira_map_feature_spaces, cira.cira_get_project_overview} <= set(cira.TOOLS)
