"""V2 资产池、自定义分组、存放位置搜索与数量流转测试。"""

from __future__ import annotations


def test_v2_seed_data_and_dashboard_no_low_stock_alert(client):
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["version"] == "3.4.0"

    dash = client.get("/api/dashboard", params={"user_id": "usr_me", "scope": "team"}).json()
    assert dash["total_skus"] == 10
    assert "location_count" not in dash
    assert dash["group_count"] == 6
    assert "low_stock_count" not in dash  # 已按需求移除低库存预警
    assert dash["in_use_items"] == 3  # seeded project 占用 STM32, OLED, TB6612 各 1 件


def test_custom_groups_and_part_reuse_fields(client):
    grp = client.post("/api/groups", json={"name": "FPGA与CPLD", "icon": "💎", "color": "indigo"}).json()
    assert grp["name"] == "FPGA与CPLD"

    dup = client.post("/api/groups", json={"name": "FPGA与CPLD"})
    assert dup.status_code == 409

    prt = client.post(
        "/api/parts",
        json={
            "name": "Tang Nano 9K FPGA 开发板",
            "model": "GW1NR-9C",
            "lcsc_code": "C289900",
            "group_id": grp["id"],
            "location_note": "实验台C-03盒",
            "quantity": 2,
            "unit_price": 69.0,
            "owner_id": "usr_me",
        },
    ).json()
    assert prt["group_name"] == "FPGA与CPLD"
    assert prt["location_note"] == "实验台C-03盒"
    assert prt["available_qty"] == 2

    # 支持直接按存放位置关键词搜索，也支持更新存放位置
    by_loc = client.get("/api/parts", params={"q": "C-03"}).json()
    assert any(p["id"] == prt["id"] for p in by_loc)
    updated = client.patch(f"/api/parts/{prt['id']}", json={"location_note": "宿舍蓝盒2号"}).json()
    assert updated["location_note"] == "宿舍蓝盒2号"

    # 删除分组后物料不丢失，仅变为未分组
    assert client.delete(f"/api/groups/{grp['id']}").status_code == 204
    fetched = client.get("/api/parts", params={"q": "GW1NR-9C"}).json()[0]
    assert fetched["group_id"] is None

    # 追加采购入库与损耗报废
    after_in = client.post(f"/api/parts/{prt['id']}/stock", json={"change_type": "in", "amount": 1}).json()
    assert after_in["quantity"] == 3
    bad_scrap = client.post(f"/api/parts/{prt['id']}/stock", json={"change_type": "scrap", "amount": 5})
    assert bad_scrap.status_code == 400
    ok_scrap = client.post(f"/api/parts/{prt['id']}/stock", json={"change_type": "scrap", "amount": 1}).json()
    assert ok_scrap["quantity"] == 2
