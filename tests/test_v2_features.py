"""V2 新特性测试：立创查价、三人团队治理与队友共享池、AI 复用审查/灵感、MCP stdio 子进程协议。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def test_lcsc_lookup_and_team_sharing_and_governance(client):
    # 1. 立创查价：真实 C 编号命中 + 立创开发板别名匹配 + 泛词不误匹配
    lc = client.get("/api/lcsc/price", params={"q": "C22362630", "online": False}).json()
    assert len(lc["matches"]) >= 1
    assert lc["matches"][0]["lcsc_code"] == "C22362630"
    assert lc["matches"][0]["unit_price"] == 10.51
    assert "MSPM0G3507" in lc["matches"][0]["model"]

    tmx1 = client.get("/api/lcsc/price", params={"q": "天猛星", "online": False}).json()
    assert len(tmx1["matches"]) >= 1
    assert tmx1["matches"][0]["lcsc_code"] == "C42378531"
    assert tmx1["matches"][0]["unit_price"] == 49.9

    tmx2 = client.get("/api/lcsc/price", params={"q": "天猛星MSPM0G3507", "online": False}).json()
    assert len(tmx2["matches"]) >= 1
    assert tmx2["matches"][0]["lcsc_code"] == "C42378531"
    assert tmx2["matches"][0]["model"] == "LCKFB-TMX-MSPM0G3507"

    both = client.get("/api/lcsc/price", params={"q": "MSPM0G3507", "online": False}).json()
    codes = [m["lcsc_code"] for m in both["matches"]]
    assert "C42378531" in codes and "C22362630" in codes

    noise = client.get("/api/lcsc/price", params={"q": "未知测试模块开发板", "online": False}).json()
    assert noise["matches"] == []

    # 2. 创建第 4 位新同学并验证好友接口已下线 + 仅同队队友共享硬件池
    u4 = client.post("/api/users", json={"name": "赵同学", "role_tag": "电源设计"}).json()
    assert "friend_code" not in u4
    assert client.post(f"/api/users/{u4['id']}/friends", json={"friend_code": "PB-ME01"}).status_code == 404

    u4_part = client.post(
        "/api/parts",
        json={"name": "赵同学专有示波器探头", "model": "P6100", "owner_id": u4["id"], "shared": True, "quantity": 1},
    ).json()
    # 未入队时 usr_me 的队友共享池不可见 u4 的硬件
    pool_before = client.get("/api/parts", params={"user_id": "usr_me", "scope": "team"}).json()
    assert not any(p["id"] == u4_part["id"] for p in pool_before)

    joined = client.post("/api/teams/join", json={"invite_code": "EDC2026", "user_id": u4["id"]})
    assert joined.status_code == 200
    assert client.post("/api/teams/join", json={"invite_code": "EDC2026", "user_id": u4["id"]}).status_code == 400
    # 入队后 usr_me 的队友共享池立即可见 u4 的共享硬件
    pool_joined = client.get("/api/parts", params={"user_id": "usr_me", "scope": "team"}).json()
    assert any(p["id"] == u4_part["id"] for p in pool_joined)

    # 2B. 队长权限与退出机制：非队长不能踢人、队长可踢出、成员可退出、队长可转让、最后一人退出自动解散
    # 非队长 (usr_lin) 尝试踢出 u4 -> 403
    assert client.delete(f"/api/teams/team_edc01/members/{u4['id']}", params={"actor_id": "usr_lin"}).status_code == 403
    # 队长 (usr_me) 踢出 u4 -> 200，且踢出后不再共享给 usr_me
    kicked = client.delete(f"/api/teams/team_edc01/members/{u4['id']}", params={"actor_id": "usr_me"})
    assert kicked.status_code == 200
    pool_kicked = client.get("/api/parts", params={"user_id": "usr_me", "scope": "team"}).json()
    assert not any(p["id"] == u4_part["id"] for p in pool_kicked)

    # 队长直接拉已注册成员 u4 进队 -> 200
    assert client.post("/api/teams/team_edc01/members", json={"actor_id": "usr_me", "user_id": u4["id"]}).status_code == 200
    # u4 主动退出 -> 200，退出后不再共享
    left = client.delete(f"/api/teams/team_edc01/members/{u4['id']}", params={"actor_id": u4["id"]})
    assert left.status_code == 200
    assert left.json()["disbanded"] is False
    pool_left = client.get("/api/parts", params={"user_id": "usr_me", "scope": "team"}).json()
    assert not any(p["id"] == u4_part["id"] for p in pool_left)

    # 创建新小队测试：拉人 -> 转让队长 -> 最后一人退出自动解散
    t2 = client.post("/api/teams", json={"name": "临时测试小队", "created_by": "usr_me"}).json()
    assert client.post(f"/api/teams/{t2['id']}/members", json={"actor_id": "usr_me", "user_id": u4["id"]}).status_code == 200
    assert client.post(f"/api/teams/{t2['id']}/transfer-leader", json={"actor_id": "usr_me", "new_leader_id": u4["id"]}).status_code == 200
    assert client.delete(f"/api/teams/{t2['id']}/members/usr_me", params={"actor_id": "usr_me"}).status_code == 200
    last_leave = client.delete(f"/api/teams/{t2['id']}/members/{u4['id']}", params={"actor_id": u4["id"]}).json()
    assert last_leave["disbanded"] is True

    # 创建小队 t3 + 关联项目，验证非队长解散 403、队长主动解散 204
    t3 = client.post("/api/teams", json={"name": "解散测试小队", "created_by": "usr_me"}).json()
    assert client.post(f"/api/teams/{t3['id']}/members", json={"actor_id": "usr_me", "user_id": u4["id"]}).status_code == 200
    assert client.post("/api/projects", json={"name": "小队关联项目", "owner_id": "usr_me", "team_id": t3["id"]}).status_code == 201
    assert client.delete(f"/api/teams/{t3['id']}", params={"actor_id": u4["id"]}).status_code == 403
    assert client.delete(f"/api/teams/{t3['id']}", params={"actor_id": "usr_me"}).status_code == 204
    net_me = client.get("/api/users/usr_me/network").json()
    assert "friends" not in net_me
    assert not any(t["id"] == t3["id"] for t in net_me["teams"])

    # 3. 个人视角 vs 团队共享视角区分
    mine = client.get("/api/parts", params={"user_id": "usr_me", "scope": "mine"}).json()
    team = client.get("/api/parts", params={"user_id": "usr_me", "scope": "team"}).json()
    assert len(team) > len(mine)  # 团队池包含林同学与陈同学的共享硬件

    # 4. 用户名不与视角代称冲突
    users = client.get("/api/users").json()
    me = next(u for u in users if u["id"] == "usr_me")
    assert me["name"] == "队长"


def test_ai_review_inspiration_and_adopt(client):
    rev = client.post(
        "/api/ai/review",
        json={"project_goal": "我要做电赛视觉小车，需要主控、视觉识别、陀螺仪、电机驱动、OLED和灰度巡线", "user_id": "usr_me", "scope": "team"},
    )
    assert rev.status_code == 200
    r_data = rev.json()
    assert len(r_data["reusable_parts"]) >= 3
    assert any("灰度" in m["part_name"] for m in r_data["missing_parts"])

    ins = client.post("/api/ai/inspire", json={"preference": "电赛", "user_id": "usr_me", "scope": "team"})
    assert ins.status_code == 200
    assert len(ins.json()["ideas"]) >= 2

    adopted = client.post(
        "/api/ai/adopt-project",
        json={
            "name": r_data["suggested_project_name"],
            "description": r_data["summary"],
            "log_id": r_data["log_id"],
            "items": [{"part_id": "prt_k230", "part_name": "CanMV K230", "required_qty": 1}],
        },
    )
    assert adopted.status_code == 200
    assert adopted.json()["project_id"].startswith("prj_")


def test_mcp_server_stdio_protocol(tmp_path: Path):
    """直接启动 mcp_server.py 子进程，验证精简后的 2 个核心 MCP 工具（读取硬件 + 写入引导推送）。"""
    root_dir = Path(__file__).resolve().parent.parent
    db_file = tmp_path / "mcp_test.db"
    env = dict(os.environ)
    env["PARTBOX_DB_PATH"] = str(db_file)
    env["PYTHONIOENCODING"] = "utf-8"
    # 确保测试走本地库而不连外部 VPS
    env.pop("PARTBOX_REMOTE_URL", None)
    env.pop("PARTBOX_USERNAME", None)
    env.pop("PARTBOX_PASSWORD", None)
    env.pop("PARTBOX_TOKEN", None)

    sample_doc = tmp_path / "OLED_SSD1306_规格书.md"
    sample_doc.write_text("# 0.96寸 OLED\n驱动芯片 SSD1306，I2C 接口，3.3V~5V 供电", encoding="utf-8")

    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "read_hardware_inventory",
                "arguments": {
                    "only_available": False,
                    "include_team": True,
                    "include_manuals": True,
                    "required_items": ["K230", "八路灰度巡线"],
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "ingest_hardware_to_vps",
                "arguments": {
                    "mode": "prepare",
                    "datasheet_path": str(sample_doc),
                    "kit_name": "测试传感器套件",
                },
            },
        },
    ]
    stdin_payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in reqs) + "\n"

    proc = subprocess.run(
        [sys.executable, str(root_dir / "mcp_server.py")],
        input=stdin_payload,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        timeout=15,
    )
    assert proc.returncode == 0
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(lines) == 4  # notification has no response
    assert lines[0]["result"]["serverInfo"]["name"] == "partbox-mcp"

    tool_names = [t["name"] for t in lines[1]["result"]["tools"]]
    assert tool_names == ["read_hardware_inventory", "ingest_hardware_to_vps"]

    read_res = json.loads(lines[2]["result"]["content"][0]["text"])
    assert read_res["source"] == "local_db"
    assert read_res["total_count"] >= 1
    assert any("K230" in x["matched_name"] for x in read_res["bom_check"]["available_now"])
    assert "八路灰度巡线" in read_res["bom_check"]["missing"]

    prep_res = json.loads(lines[3]["result"]["content"][0]["text"])
    assert prep_res["status"] == "awaiting_user_confirmation"
    assert prep_res["mode"] == "prepare"
    assert prep_res["parsed_summary"]["item_count"] == 1
    assert prep_res["parsed_summary"]["kit_name"] == "测试传感器套件"
    assert len(prep_res["guided_questions"]) >= 3
    assert "SSD1306" in prep_res["items"][0]["model"]


def test_ai_multi_model_settings_lifecycle(client):
    # 1. 初次读取自动迁移为 1 条已保存模型配置
    s0 = client.get("/api/settings").json()
    assert len(s0["models"]) == 1
    first_id = s0["models"][0]["id"]
    assert s0["active_model_id"] == first_id
    assert s0["models"][0]["is_active"] is True

    # 2. 添加第 2 个模型（通义千问），自动激活并仅返回脱敏密钥
    s1 = client.post(
        "/api/settings/models",
        json={
            "name": "通义千问 Plus",
            "api_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "model": "qwen-plus",
            "api_key": "sk-secret-1234567890",
            "activate": True,
        },
    )
    assert s1.status_code == 201
    d1 = s1.json()
    assert len(d1["models"]) == 2
    assert d1["model"] == "qwen-plus"
    assert d1["has_api_key"] is True
    assert "sk-secret-1234567890" not in json.dumps(d1, ensure_ascii=False)
    second_id = d1["active_model_id"]
    assert second_id != first_id

    # 3. 切换回第 1 个模型
    s2 = client.post(f"/api/settings/models/{first_id}/activate")
    assert s2.status_code == 200
    assert s2.json()["active_model_id"] == first_id

    # 4. 修改第 2 个模型名称但留空 api_key，不应覆盖原密钥
    s3 = client.put(
        f"/api/settings/models/{second_id}",
        json={"name": "Qwen Max", "model": "qwen-max", "api_key": ""},
    )
    assert s3.status_code == 200
    edited = next(m for m in s3.json()["models"] if m["id"] == second_id)
    assert edited["name"] == "Qwen Max"
    assert edited["model"] == "qwen-max"
    assert edited["has_api_key"] is True

    # 5. 删除当前激活模型时自动切换剩余模型为激活；删光最后一个后不再复活旧默认项
    s4 = client.delete(f"/api/settings/models/{first_id}")
    assert s4.status_code == 200
    assert len(s4.json()["models"]) == 1
    assert s4.json()["active_model_id"] == second_id

    s5 = client.delete(f"/api/settings/models/{second_id}")
    assert s5.status_code == 200
    assert s5.json()["models"] == []
    assert client.get("/api/settings").json()["models"] == []


def test_multi_vendor_and_ai_manual_price_lookup(client):
    # 1. 主流开发板多品牌查询：正点原子 & 野火电子
    atk = client.get("/api/lcsc/price", params={"q": "正点原子精英", "online": False}).json()
    assert len(atk["matches"]) >= 1
    assert atk["matches"][0]["vendor"] == "正点原子"
    assert atk["matches"][0]["model"] == "ATK-ELITE-STM32F103"
    assert atk["matches"][0]["unit_price"] == 218.0
    assert any(v["vendor"] == "正点原子" for v in atk["vendor_links"])

    ebf = client.get("/api/lcsc/price", params={"q": "野火指南者", "online": False}).json()
    assert len(ebf["matches"]) >= 1
    assert ebf["matches"][0]["vendor"] == "野火电子"
    assert ebf["matches"][0]["model"] == "EBF-ZHINANZHE-F103"
    assert ebf["matches"][0]["unit_price"] == 179.0

    # 2. 创建无品牌线索的通用硬件，仅通过上传手册正文识别为野火指南者并回写 price_source
    prt = client.post(
        "/api/parts",
        json={"name": "我的STM32开发板", "model": "", "owner_id": "usr_me", "quantity": 1, "unit_price": 0},
    ).json()
    manual_md = "# 硬件说明\n本板卡为野火指南者 STM32F103VET6 开发板，EmbedFire 官方原理图配套。".encode("utf-8")
    up = client.post(
        f"/api/parts/{prt['id']}/manuals",
        params={"filename": "board_readme.md", "title": "开发板说明", "uploaded_by": "usr_me"},
        content=manual_md,
    )
    assert up.status_code == 201

    ai_res = client.post(
        "/api/price/ai-lookup",
        json={"part_id": prt["id"], "use_ai": False},
    )
    assert ai_res.status_code == 200
    data = ai_res.json()
    assert len(data["used_manuals"]) == 1
    assert data["used_manuals"][0]["has_text"] is True
    assert data["price_source"] == "野火电子"
    assert data["identified_brand"] == "野火电子"
    assert data["unit_price"] == 179.0

    # 3. 保存分类价格来源（立创 / 正点原子 / 野火）到数据库并正确返回
    patched = client.patch(
        f"/api/parts/{prt['id']}",
        json={"unit_price": data["unit_price"], "price_source": data["price_source"]},
    )
    assert patched.status_code == 200
    assert patched.json()["price_source"] == "野火电子"
    assert patched.json()["unit_price"] == 179.0

    listed = client.get("/api/parts", params={"q": "我的STM32开发板"}).json()
    assert listed[0]["price_source"] == "野火电子"

    # 4. 显式野火品牌硬件（即使残留立创 C8734 编号）优先命中野火小智且不被立创裸芯片劫持
    yf_direct = client.get("/api/lcsc/price", params={"q": "野火stm32f103c8t6", "online": False}).json()
    assert len(yf_direct["matches"]) >= 1
    assert yf_direct["matches"][0]["vendor"] == "野火电子"
    assert "小智" in yf_direct["matches"][0]["name"]
    assert yf_direct["matches"][0]["lcsc_code"] == ""
    assert not any(m["lcsc_code"] == "C8734" for m in yf_direct["matches"])
    assert yf_direct["vendor_links"][0]["vendor"] == "野火电子"

    prt_yf = client.post(
        "/api/parts",
        json={
            "name": "野火stm32f103c8t6",
            "model": "STM32F103C8T6",
            "lcsc_code": "C8734",
            "owner_id": "usr_me",
            "quantity": 1,
            "unit_price": 0,
        },
    ).json()
    up_yf = client.post(
        f"/api/parts/{prt_yf['id']}/manuals",
        params={"filename": "[野火小智]STM32F103C8T6核心板_双USB款_规格书V1.0.2.pdf", "title": "野火规格书", "uploaded_by": "usr_me"},
        content=b"EmbedFire STM32F103C8T6",
    )
    assert up_yf.status_code == 201

    ai_yf = client.post("/api/price/ai-lookup", json={"part_id": prt_yf["id"], "use_ai": False}).json()
    assert ai_yf["price_source"] == "野火电子"
    assert ai_yf["identified_brand"] == "野火电子"
    assert ai_yf["lcsc_code"] == ""
    assert ai_yf["unit_price"] == 10.8

    # 5. 未收录细分型号的野火板卡即使带 C8734 也绝不误标为立创商城
    ai_yf_unk = client.post(
        "/api/price/ai-lookup",
        json={"name": "野火STM32U575未知板", "model": "STM32U575", "lcsc_code": "C8734", "use_ai": False},
    ).json()
    assert ai_yf_unk["price_source"] == "野火电子"
    assert ai_yf_unk["lcsc_code"] == ""


def test_mcp_folder_scan_datasheet_parse_and_push_to_site(auth_client, tmp_path: Path):
    import zipfile
    from backend.folder_scanner import (
        parse_datasheet_file,
        push_hardware_to_partbox,
        scan_hardware_folder,
    )

    root = tmp_path / "野火小智STM32F103C8_测试资料"
    hw_dir = root / "1-硬件资料"
    mod_dir = root / "5-配套模块"
    oled_dir = mod_dir / "野火小智0.96寸OLED屏"
    hw_dir.mkdir(parents=True)
    oled_dir.mkdir(parents=True)

    core_pdf = hw_dir / "[野火小智]STM32F103C8核心板_双USB款_规格书.pdf"
    core_pdf.write_bytes(b"%PDF-1.4\n% EmbedFire STM32F103C8T6 3.3V SWD\n%%EOF")

    oled_doc = oled_dir / "野火小智0.96寸OLED规格手册.md"
    oled_doc.write_text("# OLED 0.96 I2C SSD1306 3.3V~5V", encoding="utf-8")

    # 同名 ZIP 验证文件夹+ZIP 去重，不应拆出重复条目
    with zipfile.ZipFile(mod_dir / "野火小智0.96寸OLED屏.zip", "w") as zf:
        zf.writestr("野火小智0.96寸OLED规格手册.md", "# dup")

    # 仅存在 ZIP 压缩包中的模块（含中文文件名）
    with zipfile.ZipFile(mod_dir / "野火小智激光测距模块.zip", "w") as zf:
        zf.writestr("野火小智VL53L0X激光测距规格书.md", "VL53L0X I2C 3.3V~5V 激光测距")

    scanned = scan_hardware_folder(str(root), inspect_zips=True, extract_pdf_text=True, paid_price=100.0)
    assert scanned["vendor"] == "野火电子"
    assert scanned["item_count"] == 3  # 核心板 + OLED(去重) + 激光测距(ZIP内)
    assert abs(scanned["estimated_total_price"] - 100.0) <= 0.5

    parsed_loose = parse_datasheet_file(str(oled_doc))
    assert "SSD1306" in parsed_loose["chip_codes"]
    assert "I2C" in parsed_loose["interfaces"]

    zip_ref = next(it["manuals"][0]["source_ref"] for it in scanned["items"] if "激光" in it["name"])
    assert "::" in zip_ref
    parsed_zip = parse_datasheet_file(zip_ref)
    assert "VL53L0X" in parsed_zip["chip_codes"]

    # 注册独立账号并通过 push_hardware_to_partbox 一键推送硬件与手册到网站 API
    reg = auth_client.post(
        "/api/auth/register",
        json={"username": "mcp_pusher", "password": "pw1", "name": "MCP测试员"},
    ).json()
    tok = reg["token"]

    pushed = push_hardware_to_partbox(
        items=scanned["items"],
        token=tok,
        http_client=auth_client,
        upload_manuals=True,
    )
    assert pushed["created_count"] == 3
    assert pushed["manuals_uploaded"] == 3
    assert pushed["errors"] == []

    # 幂等重推：硬件合并数量，已上传的 3 份手册自动跳过不重复上传
    pushed2 = push_hardware_to_partbox(
        items=scanned["items"],
        token=tok,
        http_client=auth_client,
        upload_manuals=True,
    )
    assert pushed2["merged_count"] == 3
    assert pushed2["manuals_uploaded"] == 0
    assert pushed2["manuals_skipped_existing"] == 3
