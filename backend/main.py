"""PartBox FastAPI 主应用入口（v3.4.0）。"""

from __future__ import annotations

from contextlib import asynccontextmanager
import mimetypes
from pathlib import Path

mimetypes.add_type("application/javascript", ".mjs")

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import auth
from backend.database import (
    CURRENT_USER_ID,
    IS_ADMIN_SESSION,
    IS_GUEST_SESSION,
    REAL_USER_ID,
    REQUEST_DB_OVERRIDE,
    init_db,
)
from backend.routes import admin, ai, import_ops, inventory, projects, team
from backend.undo import (
    capture_snapshot,
    commit_snapshot,
    describe_action,
    discard_snapshot,
    get_undo_status,
    undo_last,
)

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="PartBox", version="3.4.0", lifespan=lifespan)


@app.middleware("http")
async def disable_static_cache(request: Request, call_next):
    resp = await call_next(request)
    path = request.url.path
    if path.startswith("/static/vendor/"):
        resp.headers["Cache-Control"] = "public, max-age=604800, immutable"
    elif path == "/" or path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


@app.middleware("http")
async def undo_snapshot_middleware(request: Request, call_next):
    label = describe_action(request.method, request.url.path)
    if not label:
        return await call_next(request)

    snap = capture_snapshot()
    try:
        resp = await call_next(request)
    except Exception:
        discard_snapshot(snap)
        raise

    if 200 <= resp.status_code < 300:
        commit_snapshot(snap, label)
    else:
        discard_snapshot(snap)
    return resp


@app.middleware("http")
async def auth_context_middleware(request: Request, call_next):
    """验证会话或访客沙盒上下文，必须在 undo_snapshot_middleware 外层执行以隔离沙盒库。"""
    path = request.url.path
    is_public = (
        path == "/"
        or path.startswith("/static/")
        or path == "/api/health"
        or path.startswith("/api/auth/")
    )
    token = auth.extract_token_from_request(request)
    t_db = None
    t_uid = None
    t_real = None
    t_admin = None
    t_guest = None

    try:
        if token.startswith("guest_"):
            guest_db = auth.resolve_guest_db(token)
            if guest_db is None:
                if not is_public:
                    return JSONResponse(status_code=401, content={"detail": "体验会话已过期或已关闭，请重新开启体验或登录"})
            else:
                t_db = REQUEST_DB_OVERRIDE.set(guest_db)
                t_uid = CURRENT_USER_ID.set("usr_me")
                t_real = REAL_USER_ID.set("usr_me")
                t_admin = IS_ADMIN_SESSION.set(False)
                t_guest = IS_GUEST_SESSION.set(True)
        elif token:
            user = auth.resolve_session_user(token)
            if user is not None:
                is_admin = bool(user.get("is_admin"))
                t_real = REAL_USER_ID.set(user["id"])
                t_admin = IS_ADMIN_SESSION.set(is_admin)
                eff_uid = user["id"]
                if is_admin:
                    act_as = auth.extract_act_as_from_request(request)
                    if act_as and act_as != user["id"] and auth.can_admin_act_as(user["id"], act_as):
                        eff_uid = act_as
                t_uid = CURRENT_USER_ID.set(eff_uid)
                t_guest = IS_GUEST_SESSION.set(False)
            elif not is_public and not auth.is_trust_actor_mode():
                return JSONResponse(status_code=401, content={"detail": "登录凭证已失效，请重新登录"})
        elif not is_public and path.startswith("/api/"):
            if auth.is_trust_actor_mode():
                t_uid = CURRENT_USER_ID.set("usr_me")
                t_real = REAL_USER_ID.set("usr_me")
                t_admin = IS_ADMIN_SESSION.set(False)
                t_guest = IS_GUEST_SESSION.set(False)
            else:
                return JSONResponse(status_code=401, content={"detail": "请先登录账号或开启免注册体验模式"})

        return await call_next(request)
    finally:
        if t_guest is not None:
            IS_GUEST_SESSION.reset(t_guest)
        if t_admin is not None:
            IS_ADMIN_SESSION.reset(t_admin)
        if t_real is not None:
            REAL_USER_ID.reset(t_real)
        if t_uid is not None:
            CURRENT_USER_ID.reset(t_uid)
        if t_db is not None:
            REQUEST_DB_OVERRIDE.reset(t_db)


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(inventory.router)
app.include_router(team.router)
app.include_router(import_ops.router)
app.include_router(projects.router)
app.include_router(ai.router)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "version": "3.4.0"}


@app.get("/api/undo/status")
def undo_status() -> dict[str, Any]:
    return get_undo_status()


@app.post("/api/undo")
def perform_undo() -> dict[str, Any]:
    try:
        return undo_last()
    except LookupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
