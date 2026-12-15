"""V2 订单/立创 BOM 解析器（含立创编号与自动补价）及批量入库测试。"""

from __future__ import annotations

from backend.parser import parse_order_text


def test_parse_with_lcsc_code_and_auto_price():
    raw = """
    1. STM32F103C8T6 最小系统板 C8734 x2
    2. MPU6050 六轴传感器模块 3.3V * 3 ¥7.8
    """
    items = parse_order_text(raw)
    assert len(items) == 2
    assert items[0]["lcsc_code"] == "C8734"
    assert items[0]["quantity"] == 2
    assert items[0]["unit_price"] == 9.8  # 从立创参考目录自动补全
    assert items[0]["group_name"] == "主控与开发板"

    assert items[1]["lcsc_code"] == "C24112"
    assert items[1]["quantity"] == 3


def test_import_commit_v2_merges_and_creates_custom_group(client):
    raw = "MSPM0G3507 电赛核心板 C22362630 x2\nHC-SR04 超声波测距模块 x3"
    parsed = client.post("/api/import/parse", json={"raw_text": raw}).json()
    assert parsed["matched_existing_count"] == 1

    res = client.post(
        "/api/import/commit",
        json={
            "location_note": "桌左A-02传感器格",
            "owner_id": "usr_me",
            "shared": True,
            "supplier": "立创商城",
            "merge_existing": True,
            "items": parsed["items"],
        },
    ).json()
    assert res["merged_count"] == 1
    assert res["created_count"] == 1
    assert res["total_added_qty"] == 5


def test_kit_catalog_resolve_price_scaling_and_batch_import(client):
    # 1. 预设套装列表包含野火小智高级版与江协科技 STM32 配套套件
    kits = client.get("/api/import/kits").json()["kits"]
    ids = {k["id"] for k in kits}
    assert {"kit_ebf_xiaozhi_pro", "kit_jiangxie_stm32"}.issubset(ids)

    # 2. 按名称查价拆解「野火小智7天入门stm32高级版」
    yf = client.post(
        "/api/import/kit-resolve",
        json={"query": "野火小智7天入门stm32高级版", "use_ai": False},
    ).json()
    assert yf["kit_id"] == "kit_ebf_xiaozhi_pro"
    assert yf["vendor"] == "野火电子"
    assert yf["kit_price"] == 149.0
    assert len(yf["items"]) >= 12
    assert all(it["price_source"] == "野火电子" for it in yf["items"])

    # 3. 拆解「江协科技stm32配套」并按实付总价 180 元比例分摊单价后一键导入
    jx = client.post(
        "/api/import/kit-resolve",
        json={"query": "江协科技stm32配套", "paid_price": 180.0, "use_ai": False},
    ).json()
    assert jx["kit_id"] == "kit_jiangxie_stm32"
    assert jx["vendor"] == "江协科技"
    assert len(jx["items"]) == 14
    assert jx["kit_price"] == 180.0
    assert all(it["kit_name"] == jx["kit_name"] for it in jx["items"])
    scaled_sum = sum(it["unit_price"] * it["quantity"] for it in jx["items"])
    assert abs(scaled_sum - 180.0) <= 1.0

    jx_default = client.post(
        "/api/import/kit-resolve",
        json={"query": "江协科技stm32配套", "use_ai": False},
    ).json()
    assert jx_default["kit_price"] == 98.0

    committed = client.post(
        "/api/import/commit",
        json={
            "owner_id": "usr_me",
            "shared": True,
            "kit_name": jx["kit_name"],
            "note": f"套装入库：{jx['kit_name']}",
            "merge_existing": True,
            "items": jx["items"],
        },
    ).json()
    assert committed["created_count"] + committed["merged_count"] == len(jx["items"])

    parts_jx = client.get("/api/parts", params={"q": jx["kit_name"]}).json()
    assert len(parts_jx) == len(jx["items"])
    assert all(p["kit_name"] == jx["kit_name"] for p in parts_jx)
    assert parts_jx[0]["price_source"] == "江协科技"

    # 验证单个硬件可修改所属套装名称，也可清空移出套装
    target_id = parts_jx[0]["id"]
    patched = client.patch(f"/api/parts/{target_id}", json={"kit_name": "自定义套装A"}).json()
    assert patched["kit_name"] == "自定义套装A"
    detached = client.patch(f"/api/parts/{target_id}", json={"kit_name": ""}).json()
    assert detached["kit_name"] == ""
    client.patch(f"/api/parts/{target_id}", json={"kit_name": jx["kit_name"]})

    # 再次拆解同一套装应全部识别为可合并既有资产
    jx_again = client.post(
        "/api/import/kit-resolve",
        json={"kit_id": "kit_jiangxie_stm32", "use_ai": False},
    ).json()
    assert jx_again["matched_existing_count"] == len(jx_again["items"])

    # 验证修改套装名称与总价（PATCH /api/parts/by-kit）
    renamed_kit = "江协科技 STM32 改名版"
    upd_meta = client.patch(
        "/api/parts/by-kit",
        json={"kit_name": jx["kit_name"], "new_kit_name": renamed_kit, "total_price": 120.0},
    )
    assert upd_meta.status_code == 200
    assert upd_meta.json()["kit_name"] == renamed_kit
    assert upd_meta.json()["total_price"] == 120.0
    after_price_parts = client.get("/api/parts", params={"q": renamed_kit}).json()
    assert len(after_price_parts) == len(jx["items"])
    new_sum = sum(p["unit_price"] * p["quantity"] for p in after_price_parts)
    assert abs(new_sum - 120.0) <= 1.0

    # 验证按套装整体删除接口
    del_kit = client.delete("/api/parts/by-kit", params={"kit_name": renamed_kit})
    assert del_kit.status_code == 200
    assert del_kit.json()["deleted_count"] == len(jx["items"])
    assert client.get("/api/parts", params={"q": renamed_kit}).json() == []


def test_cross_kit_merge_isolation_and_manual_matching(auth_client, tmp_path):
    """回归测试：不同套装的同型号/包含关系同名模块不得跨套装误合并，手册挂载精准定位各自套装。"""
    from backend.folder_scanner import _match_pushed_part_id, push_hardware_to_partbox

    reg = auth_client.post(
        "/api/auth/register",
        json={"username": "kit_iso_tester", "password": "pw1", "name": "套装隔离测试员"},
    ).json()
    headers = {"Authorization": f"Bearer {reg['token']}"}

    kit_a = "野火小智 7天入门 STM32 高级版"
    kit_b = "江协科技 STM32 入门教程配套套件"

    # 1. 提交套装 A（含 MPU-6050 与 野火小智 有源蜂鸣器模块）
    res_a = auth_client.post(
        "/api/import/commit",
        headers=headers,
        json={
            "shared": True,
            "kit_name": kit_a,
            "merge_existing": True,
            "items": [
                {"name": "野火小智 六轴陀螺仪模块", "model": "MPU-6050", "quantity": 1, "unit_price": 6.5, "kit_name": kit_a},
                {"name": "野火小智 有源蜂鸣器模块", "model": "EBF-Buzzer", "quantity": 1, "unit_price": 2.0, "kit_name": kit_a},
            ],
        },
    ).json()
    assert res_a["created_count"] == 2
    assert res_a["merged_count"] == 0

    # 2. 以 merge_existing=True 提交套装 B（含同型号 MPU-6050 与子串包含同名 有源蜂鸣器模块）
    res_b = auth_client.post(
        "/api/import/commit",
        headers=headers,
        json={
            "shared": True,
            "kit_name": kit_b,
            "merge_existing": True,
            "items": [
                {"name": "MPU6050 姿态传感器模块", "model": "MPU-6050", "quantity": 1, "unit_price": 7.0, "kit_name": kit_b},
                {"name": "有源蜂鸣器模块", "model": "Buzzer-Active", "quantity": 1, "unit_price": 2.5, "kit_name": kit_b},
            ],
        },
    ).json()
    assert res_b["created_count"] == 2
    assert res_b["merged_count"] == 0

    all_parts = auth_client.get("/api/parts", params={"scope": "mine"}, headers=headers).json()
    assert len(all_parts) == 4
    mpu_a = next(p for p in all_parts if p["model"] == "MPU-6050" and p["kit_name"] == kit_a)
    mpu_b = next(p for p in all_parts if p["model"] == "MPU-6050" and p["kit_name"] == kit_b)
    buz_a = next(p for p in all_parts if "蜂鸣器" in p["name"] and p["kit_name"] == kit_a)
    buz_b = next(p for p in all_parts if "蜂鸣器" in p["name"] and p["kit_name"] == kit_b)
    assert mpu_a["id"] != mpu_b["id"]
    assert buz_a["id"] != buz_b["id"]
    assert all(p["quantity"] == 1 for p in (mpu_a, mpu_b, buz_a, buz_b))

    # 3. 再次提交套装 A 的 MPU-6050，应仅在套装 A 内合并累加，不影响套装 B
    res_a2 = auth_client.post(
        "/api/import/commit",
        headers=headers,
        json={
            "shared": True,
            "kit_name": kit_a,
            "merge_existing": True,
            "items": [
                {"name": "野火小智 六轴陀螺仪模块", "model": "MPU-6050", "quantity": 1, "unit_price": 6.5, "kit_name": kit_a},
            ],
        },
    ).json()
    assert res_a2["created_count"] == 0
    assert res_a2["merged_count"] == 1

    after_parts = auth_client.get("/api/parts", params={"scope": "mine"}, headers=headers).json()
    mpu_a_after = next(p for p in after_parts if p["id"] == mpu_a["id"])
    mpu_b_after = next(p for p in after_parts if p["id"] == mpu_b["id"])
    assert mpu_a_after["quantity"] == 2 and mpu_a_after["kit_name"] == kit_a
    assert mpu_b_after["quantity"] == 1 and mpu_b_after["kit_name"] == kit_b

    # 4. _match_pushed_part_id() 对两个套装的 MPU-6050 精准返回各自的 part_id
    assert _match_pushed_part_id(after_parts, {"name": "MPU-6050", "model": "MPU-6050", "kit_name": kit_a}) == mpu_a["id"]
    assert _match_pushed_part_id(after_parts, {"name": "MPU-6050", "model": "MPU-6050", "kit_name": kit_b}) == mpu_b["id"]

    # 5. manuals_only=True 仅补传手册到对应套装，不累加库存
    doc_a = tmp_path / "yf_mpu6050.md"
    doc_b = tmp_path / "jx_mpu6050.md"
    doc_a.write_text("# 野火 MPU6050 手册", encoding="utf-8")
    doc_b.write_text("# 江协 MPU6050 手册", encoding="utf-8")

    push_res = push_hardware_to_partbox(
        items=[
            {"name": "野火小智 六轴陀螺仪模块", "model": "MPU-6050", "kit_name": kit_a, "manuals": [{"title": "野火MPU", "source_ref": str(doc_a)}]},
            {"name": "MPU6050 姿态传感器模块", "model": "MPU-6050", "kit_name": kit_b, "manuals": [{"title": "江协MPU", "source_ref": str(doc_b)}]},
        ],
        token=reg["token"],
        http_client=auth_client,
        upload_manuals=True,
        manuals_only=True,
    )
    assert push_res["created_count"] == 0
    assert push_res["merged_count"] == 0
    assert push_res["manuals_uploaded"] == 2

    mans_a = auth_client.get(f"/api/parts/{mpu_a['id']}/manuals", headers=headers).json()
    mans_b = auth_client.get(f"/api/parts/{mpu_b['id']}/manuals", headers=headers).json()
    assert [m["filename"] for m in mans_a] == ["yf_mpu6050.md"]
    assert [m["filename"] for m in mans_b] == ["jx_mpu6050.md"]

    # 确认 manuals_only 未改动库存数量
    final_parts = auth_client.get("/api/parts", params={"scope": "mine"}, headers=headers).json()
    assert next(p for p in final_parts if p["id"] == mpu_a["id"])["quantity"] == 2
    assert next(p for p in final_parts if p["id"] == mpu_b["id"])["quantity"] == 1

    # 6. 测试 POST /api/parts/by-kit 新建套装（同时打包 1 个独立散件 + 新建 2 个模块并分摊总价）
    solo = auth_client.post(
        "/api/parts",
        headers=headers,
        json={"name": "独立OLED屏", "model": "SSD1306", "quantity": 1, "unit_price": 0},
    ).json()
    created_kit = auth_client.post(
        "/api/parts/by-kit",
        headers=headers,
        json={
            "kit_name": "自组电赛控制套件",
            "total_price": 90.0,
            "shared": True,
            "existing_part_ids": [solo["id"]],
            "new_items": [
                {"name": "核心板A", "model": "STM32G4", "quantity": 1},
                {"name": "电机驱动B", "model": "DRV8833", "quantity": 1},
            ],
        },
    )
    assert created_kit.status_code == 201
    ck = created_kit.json()
    assert ck["created_count"] == 2 and ck["attached_count"] == 1
    kit_parts = auth_client.get("/api/parts", params={"scope": "mine", "q": "自组电赛控制套件"}, headers=headers).json()
    assert len(kit_parts) == 3
    assert abs(sum(p["unit_price"] * p["quantity"] for p in kit_parts) - 90.0) <= 0.5
