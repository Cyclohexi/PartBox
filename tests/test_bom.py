"""V2 项目可复用生命周期测试：装配占用（不扣总库存）与完结一键拆机回库。"""

from __future__ import annotations


def test_reusable_assemble_and_disassemble_lifecycle(client):
    # 1. 新建项目并添加 1 件空闲 2 块的 MSPM0（需1）+ 1 件未建档器件（需1）
    prj = client.post("/api/projects", json={"name": "可拆机复用测试项目", "status": "planning"}).json()
    pid = prj["id"]

    client.post(f"/api/projects/{pid}/bom", json={"part_id": "prt_mspm0", "part_name": "MSPM0", "required_qty": 1})
    client.post(f"/api/projects/{pid}/bom", json={"part_name": "八路灰度巡线模块", "model_spec": "8CH-Grayscale", "lcsc_code": "C883104", "required_qty": 1, "estimated_price": 19.0})

    # 2. 装配占用：total_stock 仍为 2，但 available_qty 变为 1
    asm = client.post(f"/api/projects/{pid}/assemble", json={"allow_partial": True, "actor_id": "usr_me"}).json()
    assert len(asm["assembled_items"]) == 1
    assert len(asm["skipped_items"]) == 1

    mspm0 = client.get("/api/parts", params={"q": "MSPM0G3507"}).json()[0]
    assert mspm0["quantity"] == 2       # 总资产绝对不扣减！
    assert mspm0["in_use_qty"] == 1
    assert mspm0["available_qty"] == 1

    # 3. 导出缺料单，不应包含已装配的 MSPM0，只含八路灰度巡线
    md = client.get(f"/api/projects/{pid}/export-shortage", params={"format": "md"})
    assert md.status_code == 200
    assert "八路灰度巡线" in md.text
    assert "MSPM0" not in md.text

    # 4. 做完拆掉作品：一键拆机归库，MSPM0 空闲变回 2
    dis = client.post(f"/api/projects/{pid}/disassemble", params={"actor_id": "usr_me"}).json()
    assert len(dis["released_items"]) == 1
    assert dis["detail"]["project"]["status"] == "disassembled"

    mspm0_after = client.get("/api/parts", params={"q": "MSPM0G3507"}).json()[0]
    assert mspm0_after["quantity"] == 2
    assert mspm0_after["in_use_qty"] == 0
    assert mspm0_after["available_qty"] == 2
