"""多账号认证、数据与 API 隔离、入队共享及免注册临时访客沙盒测试。"""

from __future__ import annotations


def _auth_hdr(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_auth_isolation_team_sharing_and_guest_sandbox(auth_client):
    # 1. 未登录访问业务接口必须返回 401
    assert auth_client.get("/api/parts").status_code == 401
    assert auth_client.get("/api/settings").status_code == 401
    assert auth_client.get("/api/projects").status_code == 401

    # 2. 注册两位独立账号（允许极简/空密码；账号名不可重复）
    r_a = auth_client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "1", "name": "Alice", "role_tag": "控制"},
    )
    assert r_a.status_code == 201
    tok_a = r_a.json()["token"]
    uid_a = r_a.json()["user"]["id"]

    # 重名注册返回 409
    dup = auth_client.post(
        "/api/auth/register",
        json={"username": "ALICE", "password": "abc"},
    )
    assert dup.status_code == 409

    r_b = auth_client.post(
        "/api/auth/register",
        json={"username": "bob", "password": "", "name": "Bob", "role_tag": "视觉"},
    )
    assert r_b.status_code == 201
    tok_b = r_b.json()["token"]
    uid_b = r_b.json()["user"]["id"]

    # 错密码登录 401，正确密码 200；支持修改密码
    assert auth_client.post("/api/auth/login", json={"username": "alice", "password": "wrong"}).status_code == 401
    assert auth_client.post("/api/auth/login", json={"username": "alice", "password": "1"}).status_code == 200
    assert auth_client.post(
        "/api/auth/change-password",
        headers=_auth_hdr(tok_a),
        json={"old_password": "1", "new_password": "2"},
    ).status_code == 200
    assert auth_client.post("/api/auth/login", json={"username": "alice", "password": "2"}).status_code == 200

    # 3. Alice 创建私人硬件、上传手册、配置自己的 AI Key；Bob 完全看不到也不能修改/下载
    prt_a = auth_client.post(
        "/api/parts",
        headers=_auth_hdr(tok_a),
        json={"name": "Alice专属主板", "model": "ALICE-MCU", "shared": True, "quantity": 1, "unit_price": 88.0},
    ).json()
    man_a = auth_client.post(
        f"/api/parts/{prt_a['id']}/manuals",
        headers=_auth_hdr(tok_a),
        params={"filename": "alice_spec.md", "title": "Alice说明书"},
        content=b"# Alice Spec\nMSPM0G3507",
    ).json()
    mdl_a = auth_client.post(
        "/api/settings/models",
        headers=_auth_hdr(tok_a),
        json={
            "name": "Alice模型",
            "api_base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-alice-private-key-9999",
            "shared_with_team": True,
            "activate": True,
        },
    ).json()
    mdl_a_id = mdl_a["models"][0]["id"]
    prj_a = auth_client.post(
        "/api/projects",
        headers=_auth_hdr(tok_a),
        json={"name": "Alice个人项目"},
    ).json()

    # 未组队时隔离检查
    bob_parts = auth_client.get("/api/parts", headers=_auth_hdr(tok_b)).json()
    assert not any(p["id"] == prt_a["id"] for p in bob_parts)
    assert auth_client.get(f"/api/parts/{prt_a['id']}/manuals", headers=_auth_hdr(tok_b)).status_code == 403
    assert auth_client.get(man_a["url"], headers=_auth_hdr(tok_b)).status_code == 403
    assert auth_client.get(f"/api/projects/{prj_a['id']}", headers=_auth_hdr(tok_b)).status_code == 403
    bob_settings = auth_client.get("/api/settings", headers=_auth_hdr(tok_b)).json()
    assert bob_settings["models"] == []
    assert bob_settings["has_api_key"] is False

    # 4. Alice 创建小队，Bob 凭邀请码加入 -> Bob 可查看/下载手册并启用共享 AI 模型，但仍无权删改 Alice 资源
    team = auth_client.post("/api/teams", headers=_auth_hdr(tok_a), json={"name": "电赛验证队"}).json()
    assert auth_client.post(
        "/api/teams/join",
        headers=_auth_hdr(tok_b),
        json={"invite_code": team["invite_code"], "user_id": uid_b},
    ).status_code == 200

    bob_parts_team = auth_client.get("/api/parts", headers=_auth_hdr(tok_b)).json()
    assert any(p["id"] == prt_a["id"] for p in bob_parts_team)
    assert auth_client.get(man_a["url"], headers=_auth_hdr(tok_b)).status_code == 200
    assert auth_client.get(f"{man_a['url']}?download=1", headers=_auth_hdr(tok_b)).status_code == 200
    assert auth_client.patch(f"/api/parts/{prt_a['id']}", headers=_auth_hdr(tok_b), json={"quantity": 99}).status_code == 403
    assert auth_client.delete(f"/api/manuals/{man_a['id']}", headers=_auth_hdr(tok_b)).status_code == 403

    bob_settings_team = auth_client.get("/api/settings", headers=_auth_hdr(tok_b)).json()
    assert len(bob_settings_team["models"]) == 1
    assert bob_settings_team["models"][0]["is_mine"] is False
    assert "sk-alice-private-key-9999" not in str(bob_settings_team)
    assert auth_client.post(f"/api/settings/models/{mdl_a_id}/activate", headers=_auth_hdr(tok_b)).status_code == 200
    assert auth_client.put(f"/api/settings/models/{mdl_a_id}", headers=_auth_hdr(tok_b), json={"name": "篡改"}).status_code == 403
    assert auth_client.delete(f"/api/settings/models/{mdl_a_id}", headers=_auth_hdr(tok_b)).status_code == 403

    # 5. Bob 退出小队后，立即恢复完全隔离
    assert auth_client.delete(f"/api/teams/{team['id']}/members/{uid_b}", headers=_auth_hdr(tok_b)).status_code == 200
    assert not any(p["id"] == prt_a["id"] for p in auth_client.get("/api/parts", headers=_auth_hdr(tok_b)).json())
    assert auth_client.get(man_a["url"], headers=_auth_hdr(tok_b)).status_code == 403
    assert auth_client.get("/api/settings", headers=_auth_hdr(tok_b)).json()["models"] == []

    # 6. 免注册体验沙盒：完全隔离真实账号与密钥，写入不污染主库，退出/清理后数据消失
    g = auth_client.post("/api/auth/guest")
    assert g.status_code == 201
    tok_g = g.json()["token"]
    assert tok_g.startswith("guest_")

    g_parts = auth_client.get("/api/parts", headers=_auth_hdr(tok_g)).json()
    assert not any(p["id"] == prt_a["id"] for p in g_parts)
    g_set = auth_client.get("/api/settings", headers=_auth_hdr(tok_g)).json()
    assert g_set["has_api_key"] is False

    g_created = auth_client.post(
        "/api/parts",
        headers=_auth_hdr(tok_g),
        json={"name": "访客临时测试器件", "quantity": 5},
    ).json()
    assert any(p["id"] == g_created["id"] for p in auth_client.get("/api/parts", headers=_auth_hdr(tok_g)).json())
    assert not any(p["id"] == g_created["id"] for p in auth_client.get("/api/parts", headers=_auth_hdr(tok_a)).json())

    # 关闭/清理访客沙盒后，原访客 token 失效返回 401
    cl = auth_client.post(f"/api/auth/guest-cleanup?token={tok_g}")
    assert cl.status_code == 200 and cl.json()["cleaned"] is True
    assert auth_client.get("/api/parts", headers=_auth_hdr(tok_g)).status_code == 401


def test_admin_privileges_perspective_switch_and_user_deletion(auth_client):
    # 1. root 管理员登录成功，拥有管理员标识且默认同在电赛三人小队，可切换同队成员视角
    login_root = auth_client.post(
        "/api/auth/login",
        json={"username": "root", "password": "admin123"},
    )
    assert login_root.status_code == 200
    r_data = login_root.json()
    assert r_data["user"]["is_admin"] is True
    tok_root = r_data["token"]
    sw_ids = {m["id"] for m in r_data["switchable_members"]}
    assert {"usr_root", "usr_me", "usr_lin", "usr_chen"}.issubset(sw_ids)

    # 2. 注册普通账号 charlie 及一个队外账号 outsider；非管理员/访客访问 /api/admin/* 必须 403
    reg_c = auth_client.post(
        "/api/auth/register",
        json={"username": "charlie", "password": "pwd_c_init", "name": "Charlie", "role_tag": "电源"},
    ).json()
    tok_c = reg_c["token"]
    uid_c = reg_c["user"]["id"]

    reg_out = auth_client.post(
        "/api/auth/register",
        json={"username": "outsider", "password": "out_pwd", "name": "Outsider"},
    ).json()
    uid_out = reg_out["user"]["id"]

    assert auth_client.get("/api/admin/users", headers=_auth_hdr(tok_c)).status_code == 403
    assert auth_client.delete(f"/api/admin/users/{uid_out}", headers=_auth_hdr(tok_c)).status_code == 403

    tok_g = auth_client.post("/api/auth/guest").json()["token"]
    assert auth_client.get("/api/admin/users", headers=_auth_hdr(tok_g)).status_code == 403
    auth_client.post(f"/api/auth/guest-cleanup?token={tok_g}")

    # 普通账号伪造 X-PartBox-Act-As 必须被忽略
    me_c = auth_client.get(
        "/api/auth/me",
        headers={**_auth_hdr(tok_c), "X-PartBox-Act-As": "usr_lin"},
    ).json()
    assert me_c["acting_as"]["id"] == uid_c

    # 3. 管理员切换任意账号视角（含同队成员 usr_lin 与队外成员 outsider）均生效
    me_lin = auth_client.get(
        "/api/auth/me",
        headers={**_auth_hdr(tok_root), "X-PartBox-Act-As": "usr_lin"},
    ).json()
    assert me_lin["user"]["id"] == "usr_root"
    assert me_lin["acting_as"]["id"] == "usr_lin"

    me_out = auth_client.get(
        "/api/auth/me",
        headers={**_auth_hdr(tok_root), "X-PartBox-Act-As": uid_out},
    ).json()
    assert me_out["acting_as"]["id"] == uid_out

    lin_created = auth_client.post(
        "/api/parts",
        headers={**_auth_hdr(tok_root), "X-PartBox-Act-As": "usr_lin"},
        json={"name": "管理员代林同学入库", "model": "LIN-DBG", "quantity": 2},
    )
    assert lin_created.status_code == 201
    assert lin_created.json()["owner_id"] == "usr_lin"
    assert auth_client.delete(
        f"/api/parts/{lin_created.json()['id']}",
        headers={**_auth_hdr(tok_root), "X-PartBox-Act-As": "usr_lin"},
    ).status_code == 204

    # 4. 个人可修改自己的账号名/昵称/密码；管理员可查看并修改任意人的账号名与密码
    prof_res = auth_client.patch(
        "/api/auth/profile",
        headers=_auth_hdr(tok_c),
        json={"username": "charlie_self", "name": "Charlie新名", "role_tag": "主控"},
    )
    assert prof_res.status_code == 200
    assert prof_res.json()["user"]["username"] == "charlie_self"
    assert prof_res.json()["user"]["name"] == "Charlie新名"

    assert auth_client.post(
        "/api/auth/change-password",
        headers=_auth_hdr(tok_c),
        json={"old_password": "pwd_c_init", "new_password": "pwd_c_new_99"},
    ).status_code == 200

    adm_edit = auth_client.patch(
        f"/api/admin/users/{uid_out}",
        headers=_auth_hdr(tok_root),
        json={"username": "outsider_renamed", "name": "队外新名", "password": "out_new_pwd"},
    )
    assert adm_edit.status_code == 200
    assert auth_client.post("/api/auth/login", json={"username": "outsider_renamed", "password": "out_new_pwd"}).status_code == 200

    all_users = auth_client.get("/api/admin/users", headers=_auth_hdr(tok_root)).json()["users"]
    by_uname = {u["username"]: u for u in all_users}
    assert by_uname["captain"]["password_plain"] == "123456"
    assert by_uname["lin"]["password_plain"] == "123456"
    assert by_uname["chen"]["password_plain"] == "123456"
    assert by_uname["charlie_self"]["password_plain"] == "pwd_c_new_99"
    assert by_uname["outsider_renamed"]["password_plain"] == "out_new_pwd"

    # 5. Charlie 名下建硬件、手册与模型后，由 root 删除该账号，确认自身不可删(400)且目标账号及资产彻底失效
    assert auth_client.delete("/api/admin/users/usr_root", headers=_auth_hdr(tok_root)).status_code == 400

    prt_c = auth_client.post(
        "/api/parts",
        headers=_auth_hdr(tok_c),
        json={"name": "Charlie待删硬件", "quantity": 1},
    ).json()
    auth_client.post(
        f"/api/parts/{prt_c['id']}/manuals",
        headers=_auth_hdr(tok_c),
        params={"filename": "c.txt"},
        content=b"charlie manual",
    )
    auth_client.post(
        "/api/settings/models",
        headers=_auth_hdr(tok_c),
        json={"name": "CModel", "api_base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "sk-charlie"},
    )

    del_res = auth_client.delete(f"/api/admin/users/{uid_c}", headers=_auth_hdr(tok_root))
    assert del_res.status_code == 200
    assert auth_client.get("/api/parts", headers=_auth_hdr(tok_c)).status_code == 401
    assert auth_client.post("/api/auth/login", json={"username": "charlie_self", "password": "pwd_c_new_99"}).status_code == 401
    after_users = auth_client.get("/api/admin/users", headers=_auth_hdr(tok_root)).json()["users"]
    assert not any(u["id"] == uid_c for u in after_users)
