"""账号认证、会话管理、多租户隔离及免注册临时访客沙盒。"""

from __future__ import annotations

import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request

from backend.database import (
    CURRENT_USER_ID,
    IS_ADMIN_SESSION,
    IS_GUEST_SESSION,
    REAL_USER_ID,
    REQUEST_DB_OVERRIDE,
    db_session,
    get_base_data_dir,
    hash_password,
    init_db,
    is_same_team,
    new_id,
    utc_now,
    verify_password,
)
from backend.schemas import (
    AuthChangePasswordRequest,
    AuthLoginRequest,
    AuthRegisterRequest,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

GUEST_TOKEN_RE = re.compile(r"^guest_[0-9a-f]{16}$")
GUEST_TTL_SECONDS = 1800
MAX_GUEST_SANDBOXES = 50


def is_trust_actor_mode() -> bool:
    return os.environ.get("PARTBOX_TEST_TRUST_ACTOR") == "1"


def effective_user_id(fallback: str = "usr_me") -> str:
    """获取当前请求的真实操作用户 ID；生产模式严格使用已验证的会话用户。"""
    if is_trust_actor_mode():
        return fallback or CURRENT_USER_ID.get() or "usr_me"
    uid = CURRENT_USER_ID.get()
    if not uid:
        raise HTTPException(status_code=401, detail="请先登录账号或开启免注册体验模式")
    return uid


def _guest_root() -> Path:
    root = get_base_data_dir() / ".guest_sessions"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _purge_expired_guest_sandboxes() -> None:
    root = _guest_root()
    now = time.time()
    entries: list[tuple[float, Path]] = []
    for p in root.iterdir():
        if not p.is_dir() or not GUEST_TOKEN_RE.match(p.name):
            continue
        marker = p / ".last_active"
        try:
            mtime = marker.stat().st_mtime if marker.exists() else p.stat().st_mtime
        except OSError:
            mtime = 0.0
        if now - mtime > GUEST_TTL_SECONDS:
            shutil.rmtree(p, ignore_errors=True)
        else:
            entries.append((mtime, p))
    if len(entries) > MAX_GUEST_SANDBOXES:
        entries.sort(key=lambda x: x[0])
        for _, old_dir in entries[: len(entries) - MAX_GUEST_SANDBOXES]:
            shutil.rmtree(old_dir, ignore_errors=True)


def create_guest_sandbox() -> dict[str, Any]:
    _purge_expired_guest_sandboxes()
    token = f"guest_{uuid.uuid4().hex[:16]}"
    sdir = _guest_root() / token
    sdir.mkdir(parents=True, exist_ok=True)
    db_file = sdir / "partbox.db"
    tok_override = REQUEST_DB_OVERRIDE.set(db_file)
    try:
        init_db(seed_admin=False)
    finally:
        REQUEST_DB_OVERRIDE.reset(tok_override)
    (sdir / ".last_active").write_text(str(time.time()), encoding="utf-8")
    return {
        "token": token,
        "mode": "guest",
        "user": {
            "id": "usr_me",
            "username": "guest",
            "name": "体验访客",
            "role_tag": "免注册体验沙盒",
            "avatar_color": "blue",
        },
    }


def resolve_guest_db(token: str) -> Optional[Path]:
    if not token or not GUEST_TOKEN_RE.match(token):
        return None
    sdir = _guest_root() / token
    db_file = sdir / "partbox.db"
    if not sdir.is_dir() or not db_file.is_file():
        return None
    marker = sdir / ".last_active"
    try:
        marker.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass
    return db_file


def cleanup_guest_sandbox(token: str) -> bool:
    if not token or not GUEST_TOKEN_RE.match(token):
        return False
    sdir = _guest_root() / token
    if not sdir.is_dir():
        return False
    shutil.rmtree(sdir, ignore_errors=True)
    return True


def create_session(user_id: str) -> str:
    token = f"usr_{uuid.uuid4().hex}"
    now = utc_now()
    with db_session() as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, last_seen_at) VALUES (?, ?, ?, ?)",
            (token, user_id, now, now),
        )
    return token


def resolve_session_user(token: str) -> Optional[dict[str, Any]]:
    if not token or token.startswith("guest_"):
        return None
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.name, u.username, u.role_tag, u.avatar_color, u.is_admin, u.created_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE sessions SET last_seen_at = ? WHERE token = ?", (utc_now(), token))
        return dict(row)


def delete_session(token: str) -> None:
    if not token:
        return
    with db_session() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def extract_token_from_request(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.query_params.get("token") or "").strip()


def extract_act_as_from_request(request: Request) -> str:
    return (request.headers.get("x-partbox-act-as") or request.query_params.get("act_as") or "").strip()


def can_admin_act_as(admin_user_id: str, target_user_id: str) -> bool:
    if not target_user_id:
        return False
    if target_user_id == admin_user_id:
        return True
    with db_session() as conn:
        exists = conn.execute("SELECT 1 FROM users WHERE id = ?", (target_user_id,)).fetchone()
        return exists is not None


def list_switchable_members(conn: Any, admin_user_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT u.id, u.name, u.username, u.role_tag, u.avatar_color, u.is_admin, u.created_at
        FROM users u
        ORDER BY (CASE WHEN u.id = ? THEN 0 ELSE 1 END), u.created_at ASC
        """,
        (admin_user_id,),
    ).fetchall()
    result: list[dict[str, Any]] = []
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
        result.append(
            {
                "id": r["id"],
                "name": r["name"],
                "username": r["username"],
                "role_tag": r["role_tag"],
                "avatar_color": r["avatar_color"],
                "is_admin": bool(r["is_admin"]),
                "teams": [tr["name"] for tr in t_rows],
            }
        )
    return result


def require_admin() -> str:
    if IS_GUEST_SESSION.get():
        raise HTTPException(status_code=403, detail="访客模式无管理员权限")
    real_uid = REAL_USER_ID.get()
    if not real_uid:
        raise HTTPException(status_code=401, detail="请先登录管理员账号")
    if not IS_ADMIN_SESSION.get():
        raise HTTPException(status_code=403, detail="仅管理员可执行此操作")
    return real_uid


def _public_user_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    d.pop("password_hash", None)
    d.pop("password_plain", None)
    d.pop("friend_code", None)
    d["is_admin"] = bool(d.get("is_admin", 0))
    return d


@router.post("/register", status_code=201)
def register_account(payload: AuthRegisterRequest) -> dict[str, Any]:
    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="账号名不能为空")
    display_name = payload.name.strip() or username
    role_tag = payload.role_tag.strip() or "硬件开发"
    uid = new_id("usr")
    now = utc_now()
    fcode = f"PB-{uuid.uuid4().hex[:6].upper()}"
    pw_hash = hash_password(payload.password)

    with db_session() as conn:
        dup = conn.execute(
            "SELECT 1 FROM users WHERE LOWER(username) = LOWER(?) AND username != ''",
            (username,),
        ).fetchone()
        if dup is not None:
            raise HTTPException(status_code=409, detail=f"账号名「{username}」已被注册，请换一个账号名")
        conn.execute(
            """
            INSERT INTO users (id, name, username, password_hash, password_plain, role_tag, friend_code, avatar_color, is_admin, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'blue', 0, ?)
            """,
            (uid, display_name, username, pw_hash, payload.password, role_tag, fcode, now),
        )
        user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()

    token = create_session(uid)
    return {"token": token, "mode": "user", "user": _public_user_dict(user_row)}


@router.post("/login")
def login_account(payload: AuthLoginRequest) -> dict[str, Any]:
    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="请输入账号名")
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE LOWER(username) = LOWER(?) AND username != ''",
            (username,),
        ).fetchone()
        if row is None or not verify_password(payload.password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="账号或密码错误")

    token = create_session(row["id"])
    pub_user = _public_user_dict(row)
    switchable: list[dict[str, Any]] = []
    if pub_user["is_admin"]:
        with db_session() as conn:
            switchable = list_switchable_members(conn, row["id"])
    return {
        "token": token,
        "mode": "user",
        "user": pub_user,
        "acting_as": pub_user,
        "switchable_members": switchable,
    }


@router.post("/logout")
def logout_account(request: Request) -> dict[str, str]:
    token = extract_token_from_request(request)
    if token.startswith("guest_"):
        cleanup_guest_sandbox(token)
    elif token:
        delete_session(token)
    return {"message": "已退出登录"}


@router.post("/change-password")
def change_password(payload: AuthChangePasswordRequest, request: Request) -> dict[str, str]:
    token = extract_token_from_request(request)
    if token.startswith("guest_") or IS_GUEST_SESSION.get():
        raise HTTPException(status_code=403, detail="访客体验模式不支持修改密码，请先注册正式账号")
    user = resolve_session_user(token)
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录后再修改密码")
    with db_session() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        if row is None or not verify_password(payload.old_password, row["password_hash"]):
            raise HTTPException(status_code=400, detail="原密码不正确")
        conn.execute(
            "UPDATE users SET password_hash = ?, password_plain = ? WHERE id = ?",
            (hash_password(payload.new_password), payload.new_password, user["id"]),
        )
    return {"message": "密码修改成功"}


@router.patch("/profile")
def update_my_profile(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    token = extract_token_from_request(request)
    if token.startswith("guest_"):
        raise HTTPException(status_code=403, detail="访客模式不支持修改账号资料，请先注册正式账号")
    user = resolve_session_user(token)
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")

    uid = user["id"]
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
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
                (cand, uid),
            ).fetchone()
            if dup is not None:
                raise HTTPException(status_code=409, detail=f"账号名「{cand}」已被占用")
            new_username = cand

        new_name = row["name"]
        if "name" in payload and payload["name"] is not None:
            cand_name = str(payload["name"]).strip()
            new_name = cand_name or new_username

        new_role = row["role_tag"]
        if "role_tag" in payload and payload["role_tag"] is not None:
            new_role = str(payload["role_tag"]).strip() or "硬件开发"

        conn.execute(
            "UPDATE users SET username = ?, name = ?, role_tag = ? WHERE id = ?",
            (new_username, new_name, new_role, uid),
        )
        updated = conn.execute(
            "SELECT id, name, username, role_tag, avatar_color, is_admin, created_at FROM users WHERE id = ?",
            (uid,),
        ).fetchone()
    return {
        "user": _public_user_dict(updated),
        "message": "账号资料已更新",
    }


@router.post("/guest", status_code=201)
def start_guest_mode() -> dict[str, Any]:
    return create_guest_sandbox()


@router.post("/guest-cleanup")
async def cleanup_guest_mode(request: Request, token: str = "") -> dict[str, Any]:
    tok = token.strip()
    if not tok:
        tok = extract_token_from_request(request)
    if not tok:
        try:
            body = await request.json()
            if isinstance(body, dict):
                tok = str(body.get("token") or "").strip()
        except Exception:
            pass
    cleaned = cleanup_guest_sandbox(tok)
    return {"cleaned": cleaned}


@router.get("/me")
def get_auth_me(request: Request) -> dict[str, Any]:
    token = extract_token_from_request(request)
    if token.startswith("guest_"):
        if resolve_guest_db(token) is not None:
            return {
                "authenticated": True,
                "mode": "guest",
                "user": {
                    "id": "usr_me",
                    "username": "guest",
                    "name": "体验访客",
                    "role_tag": "免注册体验沙盒",
                    "avatar_color": "blue",
                    "is_admin": False,
                },
                "acting_as": None,
                "switchable_members": [],
            }
        return {"authenticated": False, "mode": None, "user": None, "acting_as": None, "switchable_members": []}
    if token:
        user = resolve_session_user(token)
        if user is not None:
            real_pub = _public_user_dict(user)
            eff_uid = CURRENT_USER_ID.get() or user["id"]
            acting_pub = real_pub
            switchable: list[dict[str, Any]] = []
            with db_session() as conn:
                if eff_uid != user["id"]:
                    act_row = conn.execute(
                        "SELECT id, name, username, role_tag, avatar_color, is_admin, created_at FROM users WHERE id = ?",
                        (eff_uid,),
                    ).fetchone()
                    if act_row is not None:
                        acting_pub = _public_user_dict(act_row)
                if real_pub["is_admin"]:
                    switchable = list_switchable_members(conn, user["id"])
            return {
                "authenticated": True,
                "mode": "user",
                "user": real_pub,
                "acting_as": acting_pub,
                "switchable_members": switchable,
            }
    return {"authenticated": False, "mode": None, "user": None, "acting_as": None, "switchable_members": []}
