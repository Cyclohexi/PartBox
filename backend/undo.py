"""全局操作撤回引擎（基于 Memento 模式：SQLite 在线快照栈 + 手册软删除回收站）。"""

from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from backend.database import get_db_path, get_manuals_dir

MAX_UNDO_STEPS = 20

_LOCK = threading.Lock()
_STACKS: dict[str, list[tuple[str, Path]]] = {}

_EXCLUDED_PATHS = {
    "/api/undo",
    "/api/undo/status",
    "/api/import/parse",
    "/api/import/kit-resolve",
    "/api/ai/review",
    "/api/ai/inspire",
    "/api/mcp/test",
}


def describe_action(method: str, path: str) -> str | None:
    """将写操作 API 映射为可读中文动作名称；只读或无需撤回的接口返回 None。"""
    m = method.upper()
    if m not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    if not path.startswith("/api/") or path.startswith("/api/auth/") or path in _EXCLUDED_PATHS:
        return None

    rules: list[tuple[str, str, str]] = [
        ("POST", r"/api/parts", "入库新硬件"),
        ("PATCH", r"/api/parts/[^/]+", "修改硬件信息"),
        ("DELETE", r"/api/parts/[^/]+", "删除硬件资产"),
        ("POST", r"/api/parts/[^/]+/stock", "调整硬件数量"),
        ("POST", r"/api/parts/[^/]+/manuals", "上传本地手册"),
        ("DELETE", r"/api/manuals/[^/]+", "删除本地手册"),
        ("POST", r"/api/groups", "新建自定义分组"),
        ("PATCH", r"/api/groups/[^/]+", "修改自定义分组"),
        ("DELETE", r"/api/groups/[^/]+", "删除自定义分组"),
        ("POST", r"/api/import/commit", "批量订单入库"),
        ("POST", r"/api/projects", "新建项目"),
        ("PATCH", r"/api/projects/[^/]+", "修改项目信息"),
        ("DELETE", r"/api/projects/[^/]+", "删除项目"),
        ("POST", r"/api/projects/[^/]+/bom", "添加 BOM 物料"),
        ("PATCH", r"/api/projects/bom/[^/]+", "修改 BOM 物料"),
        ("DELETE", r"/api/projects/bom/[^/]+", "移除 BOM 物料"),
        ("POST", r"/api/projects/[^/]+/assemble", "一键装配占用"),
        ("POST", r"/api/projects/[^/]+/disassemble", "完结并拆机回库"),
        ("POST", r"/api/ai/adopt-project", "AI 一键生成项目"),
        ("POST", r"/api/users", "注册新成员"),
        ("POST", r"/api/teams", "创建协作小队"),
        ("POST", r"/api/teams/join", "加入协作小队"),
        ("POST", r"/api/teams/[^/]+/members", "拉成员入队"),
        ("DELETE", r"/api/teams/[^/]+/members/[^/]+", "踢出/退出小队"),
        ("POST", r"/api/teams/[^/]+/transfer-leader", "转让队长"),
        ("DELETE", r"/api/teams/[^/]+", "解散小队"),
        ("PUT", r"/api/settings", "修改 AI 设置"),
        ("POST", r"/api/settings/models", "添加 AI 模型"),
        ("PUT", r"/api/settings/models/[^/]+", "修改 AI 模型"),
        ("POST", r"/api/settings/models/[^/]+/activate", "切换当前 AI 模型"),
        ("DELETE", r"/api/settings/models/[^/]+", "删除 AI 模型"),
        ("DELETE", r"/api/admin/users/[^/]+", "管理员删除账号"),
    ]
    for r_method, pattern, label in rules:
        if m == r_method and re.fullmatch(pattern, path):
            return label
    return "数据变更操作"


def _db_key() -> str:
    return str(get_db_path().resolve())


def _snapshots_dir() -> Path:
    d = get_db_path().parent / ".undo_snapshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _trash_dir() -> Path:
    return get_manuals_dir() / ".trash"


def trash_manual_file(stored_name: str) -> None:
    """将删除的手册文件移入回收站，以便撤回时无损恢复。"""
    src = get_manuals_dir() / stored_name
    if not src.is_file():
        return
    tdir = _trash_dir()
    tdir.mkdir(parents=True, exist_ok=True)
    src.replace(tdir / stored_name)


def _restore_needed_manuals(conn: sqlite3.Connection) -> None:
    tdir = _trash_dir()
    if not tdir.is_dir():
        return
    mdir = get_manuals_dir()
    mdir.mkdir(parents=True, exist_ok=True)
    rows = conn.execute("SELECT stored_name FROM part_manuals").fetchall()
    for r in rows:
        sname = r[0]
        trashed = tdir / sname
        target = mdir / sname
        if trashed.is_file() and not target.exists():
            trashed.replace(target)


def capture_snapshot() -> Path | None:
    """在执行写操作前抓取当前 SQLite 一致性快照。"""
    db_path = get_db_path()
    if not db_path.is_file():
        return None
    snap_path = _snapshots_dir() / f"snap_{uuid.uuid4().hex}.sqlite"
    with _LOCK:
        src = sqlite3.connect(str(db_path), timeout=5.0)
        dst = sqlite3.connect(str(snap_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    return snap_path


def commit_snapshot(snap_path: Path | None, label: str) -> None:
    """写操作成功提交时，将操作前快照压入撤回栈（最多保留 MAX_UNDO_STEPS 步）。"""
    if snap_path is None:
        return
    key = _db_key()
    with _LOCK:
        stack = _STACKS.setdefault(key, [])
        stack.append((label, snap_path))
        while len(stack) > MAX_UNDO_STEPS:
            _, old_path = stack.pop(0)
            old_path.unlink(missing_ok=True)


def discard_snapshot(snap_path: Path | None) -> None:
    """写操作失败（4xx/5xx）时丢弃无用快照。"""
    if snap_path is not None:
        snap_path.unlink(missing_ok=True)


def get_undo_status() -> dict[str, Any]:
    key = _db_key()
    with _LOCK:
        stack = _STACKS.get(key, [])
        return {
            "can_undo": len(stack) > 0,
            "undo_count": len(stack),
            "next_label": stack[-1][0] if stack else None,
        }


def undo_last() -> dict[str, Any]:
    """弹出最近一步快照并完整还原 SQLite 数据库与回收站内的手册文件。"""
    key = _db_key()
    db_path = get_db_path()
    with _LOCK:
        stack = _STACKS.get(key, [])
        if not stack:
            raise LookupError("没有可撤回的操作")
        label, snap_path = stack.pop()
        try:
            src = sqlite3.connect(str(snap_path))
            dst = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                src.backup(dst)
                dst.commit()
                _restore_needed_manuals(dst)
            finally:
                dst.close()
                src.close()
        finally:
            snap_path.unlink(missing_ok=True)

        return {
            "undone_label": label,
            "can_undo": len(stack) > 0,
            "undo_count": len(stack),
            "next_label": stack[-1][0] if stack else None,
        }
