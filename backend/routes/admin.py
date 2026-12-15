"""管理员控制台接口：查看所有账号与密码、切换同队视角、删除账号。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.auth import hash_password, list_switchable_members, require_admin
from backend.database import CURRENT_USER_ID, db_session, is_same_team
from backend.undo import trash_manual_file

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users")
def admin_list_users() -> dict[str, Any]:
    real_uid = require_admin()
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.password_plain, u.name, u.role_tag,
                   u.avatar_color, u.is_admin, u.created_at,
                   (SELECT COUNT(*) FROM parts p WHERE p.owner_id = u.id) AS parts_count,
                   (SELECT COUNT(*) FROM part_manuals pm
                    JOIN parts p ON p.id = pm.part_id
                    WHERE p.owner_id = u.id) AS manuals_count,
                   (SELECT COUNT(*) FROM ai_models m WHERE m.owner_id = u.id) AS models_count
            FROM users u
            ORDER BY u.is_admin DESC, u.created_at ASC
            """
        ).fetchall()

        users_out: list[dict[str, Any]] = []
        for r in rows:
            t_rows = conn.execute(
                """
                SELECT t.name
                FROM teams t
                JOIN team_members tm ON tm.team_id = t.id
                WHERE tm.user_id = ?
                ORDER BY t.created_at ASC
                """,
                (r["id"],),
            ).fetchall()
            users_out.append(
                {
                    "id": r["id"],
                    "username": r["username"],
                    "password_plain": r["password_plain"],
                    "name": r["name"],
                    "role_tag": r["role_tag"],
                    "avatar_color": r["avatar_color"],
                    "is_admin": bool(r["is_admin"]),
                    "created_at": r["created_at"],
                    "parts_count": int(r["parts_count"] or 0),
                    "manuals_count": int(r["manuals_count"] or 0),
                    "models_count": int(r["models_count"] or 0),
                    "teams": [tr["name"] for tr in t_rows],
                    "can_switch": True,
                    "is_self": bool(r["id"] == real_uid),
                }
            )
    return {"users": users_out}


@router.get("/switchable-members")
def admin_switchable_members() -> dict[str, Any]:
    real_uid = require_admin()
    with db_session() as conn:
        members = list_switchable_members(conn, real_uid)
    return {
        "real_user_id": real_uid,
        "active_user_id": CURRENT_USER_ID.get() or real_uid,
        "members": members,
    }


@router.patch("/users/{target_user_id}")
def admin_update_user(target_user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    require_admin()
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="账号不存在")

        new_username = row["username"]
        if "username" in payload and payload["username"] is not None:
            cand = str(payload["username"]).strip()
            if not cand:
                raise HTTPException(status_code=422, detail="账号名不能为空")
            if len(cand) > 40:
                raise HTTPException(status_code=422, detail="账号名不能超过 40 个字符")
            dup = conn.execute(
                "SELECT 1 FROM users WHERE LOWER(username) = LOWER(?) AND id != ?",
                (cand, target_user_id),
            ).fetchone()
            if dup is not None:
                raise HTTPException(status_code=409, detail=f"账号名「{cand}」已被其他账号使用")
            new_username = cand

        new_name = row["name"]
        if "name" in payload and payload["name"] is not None:
            cand_name = str(payload["name"]).strip()
            new_name = cand_name or new_username

        new_role = row["role_tag"]
        if "role_tag" in payload and payload["role_tag"] is not None:
            new_role = str(payload["role_tag"]).strip() or "硬件开发"

        new_pwd_hash = row["password_hash"]
        new_pwd_plain = row["password_plain"]
        if "password" in payload and payload["password"] is not None:
            new_pwd = str(payload["password"])
            new_pwd_hash = hash_password(new_pwd)
            new_pwd_plain = new_pwd

        conn.execute(
            """
            UPDATE users
            SET username = ?, name = ?, role_tag = ?, password_hash = ?, password_plain = ?
            WHERE id = ?
            """,
            (new_username, new_name, new_role, new_pwd_hash, new_pwd_plain, target_user_id),
        )
    return {
        "id": target_user_id,
        "username": new_username,
        "name": new_name,
        "role_tag": new_role,
        "password_plain": new_pwd_plain,
        "message": f"已更新账号「{new_name}」(@{new_username})",
    }


@router.delete("/users/{target_user_id}")
def admin_delete_user(target_user_id: str) -> dict[str, Any]:
    real_uid = require_admin()
    if target_user_id == real_uid:
        raise HTTPException(status_code=400, detail="不能删除当前登录的管理员账号")

    with db_session() as conn:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="账号不存在")
        if bool(target["is_admin"]):
            raise HTTPException(status_code=400, detail="不能删除管理员账号")

        manual_rows = conn.execute(
            """
            SELECT pm.stored_name
            FROM part_manuals pm
            JOIN parts p ON p.id = pm.part_id
            WHERE p.owner_id = ?
            """,
            (target_user_id,),
        ).fetchall()
        for mr in manual_rows:
            trash_manual_file(mr["stored_name"])

        leader_teams = conn.execute(
            "SELECT team_id FROM team_members WHERE user_id = ? AND role = 'leader'",
            (target_user_id,),
        ).fetchall()
        for lt in leader_teams:
            tid = lt["team_id"]
            remaining = conn.execute(
                "SELECT user_id FROM team_members WHERE team_id = ? AND user_id != ? ORDER BY joined_at ASC",
                (tid, target_user_id),
            ).fetchall()
            if not remaining:
                conn.execute("DELETE FROM teams WHERE id = ?", (tid,))
            else:
                new_leader_id = remaining[0]["user_id"]
                conn.execute(
                    "UPDATE team_members SET role = 'leader' WHERE team_id = ? AND user_id = ?",
                    (tid, new_leader_id),
                )
                conn.execute("UPDATE teams SET created_by = ? WHERE id = ?", (new_leader_id, tid))

        conn.execute(
            "UPDATE user_ai_prefs SET active_model_id = '' WHERE active_model_id IN (SELECT id FROM ai_models WHERE owner_id = ?)",
            (target_user_id,),
        )
        conn.execute("DELETE FROM parts WHERE owner_id = ?", (target_user_id,))
        conn.execute("DELETE FROM projects WHERE owner_id = ?", (target_user_id,))
        conn.execute("DELETE FROM ai_logs WHERE owner_id = ?", (target_user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (target_user_id,))

    return {
        "deleted_user_id": target_user_id,
        "username": target["username"],
        "name": target["name"],
        "message": f"已删除账号「{target['name']}」(@{target['username']})",
    }
