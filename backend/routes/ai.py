"""AI 硬件复用审查、灵感生成、采纳立项、AI 设置与 MCP 配置输出路由。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from backend.ai_advisor import (
    generate_hardware_inspirations,
    load_user_ai_config,
    review_project_hardware,
)
from backend.auth import effective_user_id
from backend.database import IS_GUEST_SESSION, db_session, is_same_team, new_id, utc_now
from backend.mcp_core import MCP_TOOLS_SCHEMA, handle_tool_call
from backend.price_ai import ai_lookup_hardware_price
from backend.schemas import (
    AIInspireRequest,
    AIModelCreate,
    AIModelOut,
    AIModelUpdate,
    AIPriceLookupRequest,
    AIReviewRequest,
    AdoptProjectRequest,
    SettingsOut,
    SettingsUpdate,
)

router = APIRouter(prefix="/api", tags=["ai"])


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}...{key[-4:]}"


def _row_to_model_out(r: Any, uid: str, active_id: str) -> AIModelOut:
    raw_key = (r["api_key"] or "").strip()
    keys = set(r.keys())
    owner_id = (r["owner_id"] if "owner_id" in keys else "") or ""
    owner_name = (r["owner_name"] if "owner_name" in keys else "") or ""
    shared_val = bool(r["shared_with_team"]) if "shared_with_team" in keys else True
    return AIModelOut(
        id=r["id"],
        name=r["name"],
        api_base_url=r["api_base_url"],
        model=r["model"],
        has_api_key=bool(raw_key),
        api_key_masked=_mask_key(raw_key),
        is_active=(r["id"] == active_id),
        owner_id=owner_id,
        owner_name=owner_name,
        is_mine=(owner_id == uid),
        shared_with_team=shared_val,
        created_at=r["created_at"],
    )


def _sync_active_to_app_settings(conn: Any) -> None:
    """兼容同步 usr_me 的激活模型到 app_settings。"""
    active = conn.execute(
        "SELECT * FROM ai_models WHERE owner_id = 'usr_me' AND is_active = 1 ORDER BY created_at ASC LIMIT 1"
    ).fetchone()
    if active is not None:
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('api_base_url', ?)", (active["api_base_url"],))
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('model', ?)", (active["model"],))
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('api_key', ?)", (active["api_key"],))
    else:
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('api_base_url', 'https://api.deepseek.com/v1')")
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('model', '')")
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('api_key', '')")


def _ensure_models_bootstrapped(conn: Any, uid: str) -> None:
    """首次访问时，仅将旧版 app_settings 中的单模型迁移给默认队长账号 usr_me。"""
    if uid != "usr_me":
        return
    rows = conn.execute("SELECT id, is_active FROM ai_models WHERE owner_id = 'usr_me' ORDER BY created_at ASC").fetchall()
    flag_row = conn.execute("SELECT value FROM app_settings WHERE key = 'models_initialized'").fetchone()
    initialized = flag_row is not None and flag_row["value"] == "1"

    if not rows and not initialized:
        kv = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings").fetchall()}
        base = (kv.get("api_base_url") or "https://api.deepseek.com/v1").strip()
        mdl = (kv.get("model") or "deepseek-chat").strip()
        key = (kv.get("api_key") or "").strip()
        conn.execute(
            """
            INSERT INTO ai_models (id, name, api_base_url, model, api_key, owner_id, shared_with_team, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 'usr_me', 1, 1, ?)
            """,
            (new_id("mdl"), mdl, base, mdl, key, utc_now()),
        )
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('models_initialized', '1')")
        return

    if not initialized:
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('models_initialized', '1')")

    if rows and not any(r["is_active"] for r in rows):
        conn.execute("UPDATE ai_models SET is_active = 1 WHERE id = ?", (rows[0]["id"],))
        _sync_active_to_app_settings(conn)


@router.get("/settings", response_model=SettingsOut)
def get_settings() -> SettingsOut:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        _ensure_models_bootstrapped(conn, uid)
        rows = conn.execute(
            """
            SELECT m.*, u.name AS owner_name
            FROM ai_models m
            LEFT JOIN users u ON u.id = m.owner_id
            WHERE m.owner_id = ?
               OR (
                   m.shared_with_team = 1 AND m.owner_id IN (
                       SELECT tm2.user_id FROM team_members tm1
                       JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                       WHERE tm1.user_id = ?
                   )
               )
            ORDER BY (CASE WHEN m.owner_id = ? THEN 0 ELSE 1 END), m.is_active DESC, m.created_at ASC
            """,
            (uid, uid, uid),
        ).fetchall()

    cfg = load_user_ai_config(uid)
    active_id = cfg.get("active_model_id", "")
    models_out = [_row_to_model_out(r, uid, active_id) for r in rows]
    active_out = next((m for m in models_out if m.id == active_id), models_out[0] if models_out else None)

    return SettingsOut(
        ai_mode=cfg.get("ai_mode", "auto"),
        api_base_url=active_out.api_base_url if active_out else "https://api.deepseek.com/v1",
        has_api_key=active_out.has_api_key if active_out else False,
        api_key_masked=active_out.api_key_masked if active_out else "",
        model=active_out.model if active_out else "",
        active_model_id=active_out.id if active_out else "",
        models=models_out,
    )


@router.put("/settings", response_model=SettingsOut)
def update_settings(payload: SettingsUpdate) -> SettingsOut:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        _ensure_models_bootstrapped(conn, uid)
        pref = conn.execute("SELECT active_model_id FROM user_ai_prefs WHERE user_id = ?", (uid,)).fetchone()
        active_pref_id = pref["active_model_id"] if pref else ""

        target = None
        if payload.active_model_id:
            target = conn.execute("SELECT * FROM ai_models WHERE id = ? AND owner_id = ?", (payload.active_model_id, uid)).fetchone()
        if target is None:
            target = conn.execute("SELECT * FROM ai_models WHERE owner_id = ? AND is_active = 1 ORDER BY created_at ASC LIMIT 1", (uid,)).fetchone()

        base = payload.api_base_url.strip()
        mdl = payload.model.strip()
        if target is not None and mdl:
            new_base = base or target["api_base_url"]
            new_mdl = mdl or target["model"]
            new_name = (payload.name.strip() if payload.name is not None else target["name"]) or new_mdl
            new_key = payload.api_key.strip() if payload.api_key is not None else target["api_key"]
            conn.execute("UPDATE ai_models SET is_active = 0 WHERE owner_id = ?", (uid,))
            conn.execute(
                """
                UPDATE ai_models
                SET name = ?, api_base_url = ?, model = ?, api_key = ?, is_active = 1
                WHERE id = ?
                """,
                (new_name, new_base, new_mdl, new_key, target["id"]),
            )
            active_pref_id = target["id"]
        elif mdl and (payload.api_key is not None or uid == "usr_me"):
            # 兼容直接通过旧版 PUT /settings 写入模型
            if not conn.execute("SELECT 1 FROM ai_models WHERE owner_id = ?", (uid,)).fetchone():
                mid = new_id("mdl")
                conn.execute(
                    """
                    INSERT INTO ai_models (id, name, api_base_url, model, api_key, owner_id, shared_with_team, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?)
                    """,
                    (mid, (payload.name or "").strip() or mdl, base or "https://api.deepseek.com/v1", mdl, (payload.api_key or "").strip(), uid, utc_now()),
                )
                active_pref_id = mid

        conn.execute(
            "INSERT OR REPLACE INTO user_ai_prefs (user_id, ai_mode, active_model_id) VALUES (?, ?, ?)",
            (uid, payload.ai_mode, active_pref_id),
        )
        if uid == "usr_me":
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('ai_mode', ?)", (payload.ai_mode,))
            _sync_active_to_app_settings(conn)
    return get_settings()


@router.post("/settings/models", response_model=SettingsOut, status_code=201)
def create_ai_model(payload: AIModelCreate) -> SettingsOut:
    uid = effective_user_id("usr_me")
    base = payload.api_base_url.strip()
    mdl = payload.model.strip()
    if not base or not mdl:
        raise HTTPException(status_code=400, detail="API Base URL 与模型名称不能为空")
    display_name = payload.name.strip() or mdl
    mid = new_id("mdl")
    with db_session() as conn:
        _ensure_models_bootstrapped(conn, uid)
        if payload.activate:
            conn.execute("UPDATE ai_models SET is_active = 0 WHERE owner_id = ?", (uid,))
        conn.execute(
            """
            INSERT INTO ai_models (id, name, api_base_url, model, api_key, owner_id, shared_with_team, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mid,
                display_name,
                base,
                mdl,
                payload.api_key.strip(),
                uid,
                1 if payload.shared_with_team else 0,
                1 if payload.activate else 0,
                utc_now(),
            ),
        )
        if payload.activate:
            pref = conn.execute("SELECT ai_mode FROM user_ai_prefs WHERE user_id = ?", (uid,)).fetchone()
            mode = pref["ai_mode"] if pref else "auto"
            conn.execute(
                "INSERT OR REPLACE INTO user_ai_prefs (user_id, ai_mode, active_model_id) VALUES (?, ?, ?)",
                (uid, mode, mid),
            )
        if uid == "usr_me":
            _sync_active_to_app_settings(conn)
    return get_settings()


@router.put("/settings/models/{model_id}", response_model=SettingsOut)
def update_ai_model(model_id: str, payload: AIModelUpdate) -> SettingsOut:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        row = conn.execute("SELECT * FROM ai_models WHERE id = ?", (model_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="模型配置不存在")
        if row["owner_id"] and row["owner_id"] != uid:
            raise HTTPException(status_code=403, detail="仅模型添加者本人可以修改此模型配置")
        new_base = payload.api_base_url.strip() if payload.api_base_url is not None and payload.api_base_url.strip() else row["api_base_url"]
        new_mdl = payload.model.strip() if payload.model is not None and payload.model.strip() else row["model"]
        new_name = (payload.name.strip() or new_mdl) if payload.name is not None else row["name"]
        new_key = payload.api_key.strip() if (payload.api_key is not None and payload.api_key.strip() != "") else row["api_key"]
        new_shared = (1 if payload.shared_with_team else 0) if payload.shared_with_team is not None else int(row["shared_with_team"])
        conn.execute(
            "UPDATE ai_models SET name = ?, api_base_url = ?, model = ?, api_key = ?, shared_with_team = ? WHERE id = ?",
            (new_name, new_base, new_mdl, new_key, new_shared, model_id),
        )
        if uid == "usr_me":
            _sync_active_to_app_settings(conn)
    return get_settings()


@router.post("/settings/models/{model_id}/activate", response_model=SettingsOut)
def activate_ai_model(model_id: str) -> SettingsOut:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        row = conn.execute("SELECT * FROM ai_models WHERE id = ?", (model_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="模型配置不存在")
        if row["owner_id"] != uid:
            if not (bool(row["shared_with_team"]) and is_same_team(conn, uid, row["owner_id"])):
                raise HTTPException(status_code=403, detail="无权使用非同队队友的 AI 模型")
        else:
            conn.execute("UPDATE ai_models SET is_active = 0 WHERE owner_id = ?", (uid,))
            conn.execute("UPDATE ai_models SET is_active = 1 WHERE id = ?", (model_id,))
        pref = conn.execute("SELECT ai_mode FROM user_ai_prefs WHERE user_id = ?", (uid,)).fetchone()
        mode = pref["ai_mode"] if pref else "auto"
        conn.execute(
            "INSERT OR REPLACE INTO user_ai_prefs (user_id, ai_mode, active_model_id) VALUES (?, ?, ?)",
            (uid, mode, model_id),
        )
        if uid == "usr_me" and row["owner_id"] == "usr_me":
            _sync_active_to_app_settings(conn)
    return get_settings()


@router.delete("/settings/models/{model_id}", response_model=SettingsOut)
def delete_ai_model(model_id: str) -> SettingsOut:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        row = conn.execute("SELECT * FROM ai_models WHERE id = ?", (model_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="模型配置不存在")
        if row["owner_id"] and row["owner_id"] != uid:
            raise HTTPException(status_code=403, detail="仅模型添加者本人可以删除此模型配置")
        if uid == "usr_me":
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('models_initialized', '1')")
        conn.execute("DELETE FROM ai_models WHERE id = ?", (model_id,))
        remaining = conn.execute("SELECT id, is_active FROM ai_models WHERE owner_id = ? ORDER BY created_at ASC", (uid,)).fetchall()
        next_active = ""
        if remaining:
            if not any(r["is_active"] for r in remaining):
                conn.execute("UPDATE ai_models SET is_active = 1 WHERE id = ?", (remaining[0]["id"],))
                next_active = remaining[0]["id"]
            else:
                next_active = next(r["id"] for r in remaining if r["is_active"])
        pref = conn.execute("SELECT ai_mode, active_model_id FROM user_ai_prefs WHERE user_id = ?", (uid,)).fetchone()
        if pref and pref["active_model_id"] == model_id:
            conn.execute(
                "INSERT OR REPLACE INTO user_ai_prefs (user_id, ai_mode, active_model_id) VALUES (?, ?, ?)",
                (uid, pref["ai_mode"], next_active),
            )
        if uid == "usr_me":
            _sync_active_to_app_settings(conn)
    return get_settings()


@router.post("/ai/review")
async def ai_review(payload: AIReviewRequest) -> dict[str, Any]:
    uid = effective_user_id(payload.user_id)
    return await review_project_hardware(payload.project_goal, payload.scope, uid)


@router.post("/ai/inspire")
async def ai_inspire(payload: AIInspireRequest) -> dict[str, Any]:
    uid = effective_user_id(payload.user_id)
    return await generate_hardware_inspirations(payload.preference, payload.scope, uid)


@router.post("/price/ai-lookup")
async def ai_price_lookup(payload: AIPriceLookupRequest) -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    return await ai_lookup_hardware_price(
        part_id=payload.part_id,
        name=payload.name,
        model=payload.model,
        lcsc_code=payload.lcsc_code,
        group_name=payload.group_name,
        extra_manual_names=payload.extra_manual_names,
        use_ai=payload.use_ai,
        user_id=uid,
    )


@router.post("/ai/adopt-project")
def adopt_ai_project(payload: AdoptProjectRequest) -> dict[str, Any]:
    """一键将 AI 审查或灵感方案落地为真实的项目 BOM 清单。"""
    uid = effective_user_id(payload.owner_id)
    pid = new_id("prj")
    now = utc_now()
    with db_session() as conn:
        trow = conn.execute("SELECT team_id FROM team_members WHERE user_id = ? ORDER BY joined_at ASC LIMIT 1", (uid,)).fetchone()
        team_id = trow["team_id"] if trow else None
        conn.execute(
            "INSERT INTO projects (id, name, status, description, owner_id, team_id, created_at, updated_at) VALUES (?, ?, 'planning', ?, ?, ?, ?, ?)",
            (pid, payload.name.strip(), payload.description.strip(), uid, team_id, now, now),
        )
        for it in payload.items:
            part_id = it.part_id or None
            if part_id:
                exists = conn.execute("SELECT 1 FROM parts WHERE id = ?", (part_id,)).fetchone()
                if exists is None:
                    part_id = None
            conn.execute(
                """
                INSERT INTO bom_items (
                    id, project_id, part_id, part_name, model_spec, lcsc_code,
                    required_qty, allocated_qty, estimated_price, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    new_id("bom"),
                    pid,
                    part_id,
                    it.part_name.strip(),
                    it.model_spec.strip(),
                    it.lcsc_code.strip().upper(),
                    it.required_qty,
                    round(it.estimated_price, 2),
                    it.note.strip(),
                    now,
                ),
            )
        if payload.log_id:
            conn.execute("UPDATE ai_logs SET adopted = 1 WHERE id = ?", (payload.log_id,))
    return {"project_id": pid, "name": payload.name.strip()}


@router.get("/ai/logs")
def get_ai_logs() -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_logs WHERE owner_id = ? ORDER BY created_at DESC LIMIT 30",
            (uid,),
        ).fetchall()
        return {"logs": [dict(r) for r in rows]}


@router.get("/mcp/config")
def get_mcp_config(request: Request) -> dict[str, Any]:
    root_dir = Path(__file__).resolve().parent.parent.parent
    mcp_script = str(root_dir / "mcp_server.py")
    python_exe = sys.executable

    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if host and not host.startswith("testserver"):
        remote_url = f"{proto}://{host}".rstrip("/")
    else:
        remote_url = "http://127.0.0.1:8000"

    is_guest = bool(IS_GUEST_SESSION.get())
    matched_username = "<请先注册正式账号>"
    matched_password = "<请先设置密码>"
    matched_name = "访客体验"

    if not is_guest:
        uid = effective_user_id("usr_me")
        with db_session() as conn:
            row = conn.execute(
                "SELECT username, password_plain, name FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
        if row is not None:
            matched_username = row["username"] or uid
            matched_password = row["password_plain"] if row["password_plain"] is not None else ""
            matched_name = row["name"] or matched_username

    claude_style_config = {
        "mcpServers": {
            "partbox": {
                "command": python_exe,
                "args": [mcp_script],
                "env": {
                    "PARTBOX_REMOTE_URL": remote_url,
                    "PARTBOX_USERNAME": matched_username,
                    "PARTBOX_PASSWORD": matched_password,
                },
            }
        }
    }
    return {
        "server_name": "partbox",
        "python_executable": python_exe,
        "script_path": mcp_script,
        "matched_account": {
            "username": matched_username,
            "name": matched_name,
            "is_guest": is_guest,
            "remote_url": remote_url,
        },
        "config_json": json.dumps(claude_style_config, ensure_ascii=False, indent=2),
        "tools": MCP_TOOLS_SCHEMA,
    }


@router.post("/mcp/test")
def test_mcp_tool(payload: dict[str, Any]) -> dict[str, Any]:
    tool_name = str(payload.get("name") or "")
    args = payload.get("arguments") or {}
    return handle_tool_call(tool_name, args, user_id=effective_user_id("usr_me"))
