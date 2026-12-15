"""电赛三人小队与局域网互联信息路由。"""

from __future__ import annotations

import socket
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response

from backend.auth import effective_user_id
from backend.database import db_session, new_id, utc_now
from backend.schemas import (
    TeamCreate,
    TeamJoinRequest,
    TeamMemberAddRequest,
    TeamTransferLeaderRequest,
    UserCreate,
    UserOut,
)

router = APIRouter(prefix="/api", tags=["team"])


def _detect_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")) and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if not ip.startswith(("127.", "169.254.")):
                if ip in ips:
                    ips.remove(ip)
                ips.insert(0, ip)
    except Exception:
        pass
    return ips


@router.get("/users", response_model=list[UserOut])
def list_users() -> list[UserOut]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
        return [
            UserOut(
                id=r["id"],
                name=r["name"],
                username=r["username"] if "username" in set(r.keys()) else "",
                role_tag=r["role_tag"],
                avatar_color=r["avatar_color"],
                is_admin=bool(r["is_admin"]) if "is_admin" in set(r.keys()) else False,
                created_at=r["created_at"],
            )
            for r in rows
        ]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(payload: UserCreate) -> UserOut:
    uid = new_id("usr")
    now = utc_now()
    # 保留内部唯一值以兼容历史库表上的 UNIQUE(friend_code) 约束
    internal_code = f"PB-{uuid.uuid4().hex[:6].upper()}"
    with db_session() as conn:
        conn.execute(
            "INSERT INTO users (id, name, role_tag, friend_code, avatar_color, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, payload.name.strip(), payload.role_tag.strip(), internal_code, payload.avatar_color, now),
        )
    return UserOut(
        id=uid,
        name=payload.name.strip(),
        role_tag=payload.role_tag.strip(),
        avatar_color=payload.avatar_color,
        created_at=now,
    )


@router.get("/users/{user_id}/network")
def get_user_network(user_id: str) -> dict[str, Any]:
    uid = effective_user_id(user_id)
    with db_session() as conn:
        me = conn.execute(
            "SELECT id, name, username, role_tag, avatar_color, created_at FROM users WHERE id = ?",
            (uid,),
        ).fetchone()
        if me is None:
            raise HTTPException(status_code=404, detail="成员不存在")

        # 多租户隔离：不向普通用户暴露站内其他未同队的注册账号，入队仅支持通过邀请码
        all_users: list[Any] = []

        team_rows = conn.execute(
            """
            SELECT t.*
            FROM teams t
            JOIN team_members tm ON tm.team_id = t.id
            WHERE tm.user_id = ?
            ORDER BY t.created_at ASC
            """,
            (uid,),
        ).fetchall()

        teams_out: list[dict[str, Any]] = []
        for t in team_rows:
            members = conn.execute(
                """
                SELECT u.id, u.name, u.username, u.role_tag, u.avatar_color, u.created_at, tm.role AS team_role,
                       (SELECT COUNT(*) FROM parts p WHERE p.owner_id = u.id AND p.shared = 1) AS shared_parts_count,
                       (SELECT COALESCE(SUM(p.quantity), 0) FROM parts p WHERE p.owner_id = u.id AND p.shared = 1) AS shared_qty
                FROM team_members tm
                JOIN users u ON u.id = tm.user_id
                WHERE tm.team_id = ?
                ORDER BY (CASE WHEN tm.role = 'leader' THEN 0 ELSE 1 END), u.created_at ASC
                """,
                (t["id"],),
            ).fetchall()
            member_dicts = [dict(m) for m in members]
            my_role = next((m["team_role"] for m in member_dicts if m["id"] == uid), "member")
            teams_out.append(
                {
                    "id": t["id"],
                    "name": t["name"],
                    "invite_code": t["invite_code"],
                    "description": t["description"],
                    "created_by": t["created_by"],
                    "my_role": my_role,
                    "members": member_dicts,
                }
            )

    return {
        "user": dict(me),
        "all_users": [dict(u) for u in all_users],
        "teams": teams_out,
        "lan_ips": _detect_lan_ips(),
    }


@router.post("/teams", status_code=201)
def create_team(payload: TeamCreate) -> dict[str, Any]:
    creator = effective_user_id(payload.created_by)
    tid = new_id("team")
    now = utc_now()
    invite = f"EDC{uuid.uuid4().hex[:4].upper()}"
    with db_session() as conn:
        if conn.execute("SELECT 1 FROM users WHERE id = ?", (creator,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="创建者不存在")
        conn.execute(
            "INSERT INTO teams (id, name, invite_code, description, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tid, payload.name.strip(), invite, payload.description.strip(), creator, now),
        )
        conn.execute(
            "INSERT INTO team_members (team_id, user_id, role, joined_at) VALUES (?, ?, 'leader', ?)",
            (tid, creator, now),
        )
    return {"id": tid, "name": payload.name.strip(), "invite_code": invite, "description": payload.description.strip()}


@router.post("/teams/join")
def join_team(payload: TeamJoinRequest) -> dict[str, Any]:
    uid = effective_user_id(payload.user_id)
    code = payload.invite_code.strip().upper()
    now = utc_now()
    with db_session() as conn:
        team = conn.execute("SELECT * FROM teams WHERE UPPER(invite_code) = ?", (code,)).fetchone()
        if team is None:
            raise HTTPException(status_code=404, detail=f"未找到邀请码为 {code} 的小队")
        if conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="成员不存在")
        if conn.execute(
            "SELECT 1 FROM team_members WHERE team_id = ? AND user_id = ?",
            (team["id"], uid),
        ).fetchone() is not None:
            raise HTTPException(status_code=400, detail=f"你已经在「{team['name']}」小队中")
        conn.execute(
            "INSERT INTO team_members (team_id, user_id, role, joined_at) VALUES (?, ?, 'member', ?)",
            (team["id"], uid, now),
        )
    return {"team": dict(team), "message": f"已加入「{team['name']}」"}


@router.post("/teams/{team_id}/members")
def add_team_member(team_id: str, payload: TeamMemberAddRequest) -> dict[str, Any]:
    actor = effective_user_id(payload.actor_id)
    now = utc_now()
    with db_session() as conn:
        team = conn.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            raise HTTPException(status_code=404, detail="小队不存在")
        actor_row = conn.execute(
            "SELECT role FROM team_members WHERE team_id = ? AND user_id = ?",
            (team_id, actor),
        ).fetchone()
        if actor_row is None or actor_row["role"] != "leader":
            raise HTTPException(status_code=403, detail="仅队长可以直接邀请成员加入小队")
        target = conn.execute("SELECT * FROM users WHERE id = ?", (payload.user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="待邀请成员不存在")
        if conn.execute(
            "SELECT 1 FROM team_members WHERE team_id = ? AND user_id = ?",
            (team_id, payload.user_id),
        ).fetchone() is not None:
            raise HTTPException(status_code=400, detail=f"「{target['name']}」已经在该小队中")
        conn.execute(
            "INSERT INTO team_members (team_id, user_id, role, joined_at) VALUES (?, ?, 'member', ?)",
            (team_id, payload.user_id, now),
        )
    return {"message": f"已将「{target['name']}」拉入小队"}


@router.delete("/teams/{team_id}/members/{target_user_id}")
def remove_or_leave_team(
    team_id: str,
    target_user_id: str,
    actor_id: str = Query(default="usr_me", min_length=1),
) -> dict[str, Any]:
    actor = effective_user_id(actor_id)
    with db_session() as conn:
        team = conn.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            raise HTTPException(status_code=404, detail="小队不存在")
        target_member = conn.execute(
            "SELECT tm.role, u.name FROM team_members tm JOIN users u ON u.id = tm.user_id WHERE tm.team_id = ? AND tm.user_id = ?",
            (team_id, target_user_id),
        ).fetchone()
        if target_member is None:
            raise HTTPException(status_code=404, detail="该成员不在小队中")

        is_self = actor == target_user_id
        if not is_self:
            actor_row = conn.execute(
                "SELECT role FROM team_members WHERE team_id = ? AND user_id = ?",
                (team_id, actor),
            ).fetchone()
            if actor_row is None or actor_row["role"] != "leader":
                raise HTTPException(status_code=403, detail="仅队长可以踢出队友")

        conn.execute("DELETE FROM team_members WHERE team_id = ? AND user_id = ?", (team_id, target_user_id))
        remaining = conn.execute(
            """
            SELECT tm.user_id, u.name
            FROM team_members tm
            JOIN users u ON u.id = tm.user_id
            WHERE tm.team_id = ?
            ORDER BY tm.joined_at ASC
            """,
            (team_id,),
        ).fetchall()

        if not remaining:
            conn.execute("DELETE FROM teams WHERE id = ?", (team_id,))
            return {"disbanded": True, "promoted_leader_id": None, "message": f"已退出「{team['name']}」，因无剩余成员小队已自动解散"}

        promoted_id = None
        msg = f"已退出「{team['name']}」" if is_self else f"已将「{target_member['name']}」移出小队"
        if target_member["role"] == "leader":
            promoted = remaining[0]
            promoted_id = promoted["user_id"]
            conn.execute(
                "UPDATE team_members SET role = 'leader' WHERE team_id = ? AND user_id = ?",
                (team_id, promoted_id),
            )
            conn.execute("UPDATE teams SET created_by = ? WHERE id = ?", (promoted_id, team_id))
            msg += f"，队长已自动顺延给「{promoted['name']}」"

        return {"disbanded": False, "promoted_leader_id": promoted_id, "message": msg}


@router.post("/teams/{team_id}/transfer-leader")
def transfer_team_leader(team_id: str, payload: TeamTransferLeaderRequest) -> dict[str, Any]:
    actor = effective_user_id(payload.actor_id)
    with db_session() as conn:
        team = conn.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            raise HTTPException(status_code=404, detail="小队不存在")
        actor_row = conn.execute(
            "SELECT role FROM team_members WHERE team_id = ? AND user_id = ?",
            (team_id, actor),
        ).fetchone()
        if actor_row is None or actor_row["role"] != "leader":
            raise HTTPException(status_code=403, detail="仅当前队长可以转让队长权限")
        target = conn.execute(
            "SELECT tm.user_id, u.name FROM team_members tm JOIN users u ON u.id = tm.user_id WHERE tm.team_id = ? AND tm.user_id = ?",
            (team_id, payload.new_leader_id),
        ).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="新队长不在该小队中")
        if payload.new_leader_id == actor:
            raise HTTPException(status_code=400, detail="你已经是当前队长")

        conn.execute("UPDATE team_members SET role = 'member' WHERE team_id = ? AND user_id = ?", (team_id, actor))
        conn.execute("UPDATE team_members SET role = 'leader' WHERE team_id = ? AND user_id = ?", (team_id, payload.new_leader_id))
        conn.execute("UPDATE teams SET created_by = ? WHERE id = ?", (payload.new_leader_id, team_id))
    return {"message": f"已将「{team['name']}」队长转让给「{target['name']}」"}


@router.patch("/teams/{team_id}")
def update_team(team_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    actor = effective_user_id(str(payload.get("actor_id") or "usr_me"))
    with db_session() as conn:
        team = conn.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            raise HTTPException(status_code=404, detail="小队不存在")
        actor_row = conn.execute(
            "SELECT role FROM team_members WHERE team_id = ? AND user_id = ?",
            (team_id, actor),
        ).fetchone()
        if actor_row is None or actor_row["role"] != "leader":
            raise HTTPException(status_code=403, detail="仅队长可以修改小队名称和备注")

        new_name = team["name"]
        if "name" in payload and payload["name"] is not None:
            cand = str(payload["name"]).strip()
            if not cand:
                raise HTTPException(status_code=422, detail="小队名称不能为空")
            if len(cand) > 60:
                raise HTTPException(status_code=422, detail="小队名称不能超过 60 字")
            new_name = cand

        new_desc = team["description"]
        if "description" in payload and payload["description"] is not None:
            new_desc = str(payload["description"]).strip()[:300]

        conn.execute(
            "UPDATE teams SET name = ?, description = ? WHERE id = ?",
            (new_name, new_desc, team_id),
        )
    return {
        "id": team_id,
        "name": new_name,
        "description": new_desc,
        "message": f"已更新小队「{new_name}」信息",
    }


@router.delete("/teams/{team_id}", status_code=204)
def disband_team(team_id: str, actor_id: str = Query(default="usr_me", min_length=1)) -> Response:
    actor = effective_user_id(actor_id)
    with db_session() as conn:
        team = conn.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            raise HTTPException(status_code=404, detail="小队不存在")
        actor_row = conn.execute(
            "SELECT role FROM team_members WHERE team_id = ? AND user_id = ?",
            (team_id, actor),
        ).fetchone()
        if actor_row is None or actor_row["role"] != "leader":
            raise HTTPException(status_code=403, detail="仅队长可以解散小队")
        conn.execute("DELETE FROM teams WHERE id = ?", (team_id,))
    return Response(status_code=204)
