"""DOCS 다중 vault(V620): 내 Private + CIRA 프로젝트 Team vault.

vault_id 없으면 서버 기본(조회 = 전체, 생성 = Private)."""

from d94_mcp import docs


def test_list_vaults(gw):
    assert gw(docs.docs_list_vaults())[:2] == ("GET", "/docs/vaults")


def test_vault_filters(gw):
    assert gw(docs.docs_list_folders(vault_id="V1"))[2] == {"vaultId": "V1"}
    assert gw(docs.docs_list_notes(vault_id="V1"))[2]["vaultId"] == "V1"
    assert gw(docs.docs_list_note_titles(vault_id="V1"))[2] == {"vaultId": "V1"}
    assert gw(docs.docs_get_note_by_title("회의", vault_id="V1"))[2] == {"title": "회의", "vaultId": "V1"}
    assert gw(docs.docs_list_tasks(vault_id="V1"))[2]["vaultId"] == "V1"
    assert gw(docs.docs_list_folders())[2] == {}


def test_create_in_vault(gw):
    assert gw(docs.docs_create_folder("설계", vault_id="V1"))[3]["vaultId"] == "V1"
    assert gw(docs.docs_create_note("회의", vault_id="V1"))[3]["vaultId"] == "V1"


def test_registered():
    assert docs.docs_list_vaults in docs.TOOLS
