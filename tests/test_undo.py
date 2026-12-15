"""全局撤回功能（Memento 快照 + 手册软删除恢复）端到端测试。"""

from __future__ import annotations


def test_global_undo_across_parts_manuals_groups_teams_and_projects(client):
    # 0. 初始空栈状态与空撤回报错
    st0 = client.get("/api/undo/status").json()
    assert st0["can_undo"] is False
    assert st0["undo_count"] == 0
    assert client.post("/api/undo").status_code == 400

    # 1. 上传 PDF 手册 -> 删除硬件 -> 撤回后硬件与 PDF 文件均完整恢复
    pdf_bytes = b"%PDF-1.4\n% undo recovery test\n%%EOF"
    up = client.post(
        "/api/parts/prt_stm32/manuals",
        params={"filename": "STM32手册.pdf", "title": "STM32", "uploaded_by": "usr_me"},
        content=pdf_bytes,
    )
    assert up.status_code == 201
    man = up.json()

    assert client.delete("/api/parts/prt_stm32").status_code == 204
    assert not any(p["id"] == "prt_stm32" for p in client.get("/api/parts").json())

    u1 = client.post("/api/undo")
    assert u1.status_code == 200
    assert u1.json()["undone_label"] == "删除硬件资产"
    assert any(p["id"] == "prt_stm32" for p in client.get("/api/parts").json())
    restored_pdf = client.get(man["url"])
    assert restored_pdf.status_code == 200
    assert restored_pdf.content == pdf_bytes

    # 2. 删除自定义分组 -> 撤回恢复分组及关联
    assert client.delete("/api/groups/grp_mcu").status_code == 204
    assert not any(g["id"] == "grp_mcu" for g in client.get("/api/groups").json())
    u2 = client.post("/api/undo").json()
    assert u2["undone_label"] == "删除自定义分组"
    assert any(g["id"] == "grp_mcu" for g in client.get("/api/groups").json())

    # 3. 解散小队 -> 撤回恢复小队与全部成员
    members_before = {m["id"] for m in client.get("/api/users/usr_me/network").json()["teams"][0]["members"]}
    assert {"usr_me", "usr_lin", "usr_chen", "usr_root"}.issubset(members_before)
    assert client.delete("/api/teams/team_edc01", params={"actor_id": "usr_me"}).status_code == 204
    assert client.get("/api/users/usr_me/network").json()["teams"] == []
    u3 = client.post("/api/undo").json()
    assert u3["undone_label"] == "解散小队"
    teams_after = client.get("/api/users/usr_me/network").json()["teams"]
    assert len(teams_after) == 1
    assert {m["id"] for m in teams_after[0]["members"]} == members_before

    # 4. 失败请求（如 403 越权踢人）不会污染撤回栈
    before_count = client.get("/api/undo/status").json()["undo_count"]
    assert client.delete("/api/teams/team_edc01/members/usr_chen", params={"actor_id": "usr_lin"}).status_code == 403
    assert client.get("/api/undo/status").json()["undo_count"] == before_count

    # 5. 项目装配 -> 撤回还原状态与占用数
    prj = client.post("/api/projects", json={"name": "撤回测试项目", "owner_id": "usr_me"}).json()
    client.post(
        f"/api/projects/{prj['id']}/bom",
        json={"part_id": "prt_k230", "part_name": "CanMV K230", "required_qty": 1},
    )
    asm = client.post(f"/api/projects/{prj['id']}/assemble", json={"allow_partial": True, "actor_id": "usr_me"}).json()
    assert len(asm["assembled_items"]) == 1
    assert asm["detail"]["project"]["status"] == "active"

    u5 = client.post("/api/undo").json()
    assert u5["undone_label"] == "一键装配占用"
    detail = client.get(f"/api/projects/{prj['id']}").json()
    assert detail["project"]["status"] == "planning"
    assert detail["items"][0]["allocated_qty"] == 0
