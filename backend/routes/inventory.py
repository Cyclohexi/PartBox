"""资产库、自定义分组、数量流转、立创查价与硬件手册路由（V2）。"""

from __future__ import annotations

import json
import mimetypes
import sqlite3
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from backend.ai_advisor import fetch_hardware_pool
from backend.auth import effective_user_id
from backend.database import can_view_part, db_session, get_manuals_dir, new_id, utc_now
from backend.lcsc import lookup_lcsc_price
from backend.undo import trash_manual_file
from backend.schemas import (
    AssetLogOut,
    GroupCreate,
    GroupOut,
    GroupUpdate,
    PartCreate,
    PartManualOut,
    PartOut,
    PartUpdate,
    StockAdjustRequest,
)

router = APIRouter(prefix="/api", tags=["inventory"])

ALLOWED_MANUAL_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".md", ".txt"}
MAX_MANUAL_BYTES = 25 * 1024 * 1024
MANUAL_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


def _compute_occupancy_maps(conn: sqlite3.Connection) -> tuple[dict[str, int], dict[str, list[str]]]:
    rows = conn.execute(
        """
        SELECT b.part_id, b.allocated_qty, pr.name AS project_name
        FROM bom_items b
        JOIN projects pr ON pr.id = b.project_id
        WHERE b.part_id IS NOT NULL AND b.allocated_qty > 0 AND pr.status != 'disassembled'
        """
    ).fetchall()
    in_use: dict[str, int] = {}
    proj_names: dict[str, list[str]] = {}
    for r in rows:
        pid = r["part_id"]
        in_use[pid] = in_use.get(pid, 0) + int(r["allocated_qty"])
        proj_names.setdefault(pid, [])
        if r["project_name"] not in proj_names[pid]:
            proj_names[pid].append(r["project_name"])
    return in_use, proj_names


def _compute_manual_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT part_id, COUNT(*) AS cnt FROM part_manuals GROUP BY part_id").fetchall()
    return {r["part_id"]: int(r["cnt"]) for r in rows}


def _count_part_manuals(conn: sqlite3.Connection, part_id: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM part_manuals WHERE part_id = ?", (part_id,)).fetchone()[0])


def row_to_part(
    row: sqlite3.Row,
    in_use_qty: int = 0,
    active_projects: list[str] | None = None,
    manual_count: int = 0,
) -> PartOut:
    qty = int(row["quantity"])
    avail = max(0, qty - in_use_qty)
    keys = set(row.keys())
    return PartOut(
        id=row["id"],
        name=row["name"],
        model=row["model"],
        lcsc_code=row["lcsc_code"],
        group_id=row["group_id"],
        group_name=row["group_name"] if "group_name" in keys else None,
        group_icon=row["group_icon"] if "group_icon" in keys else None,
        package=row["package"],
        voltage=row["voltage"],
        location_note=row["location_note"] or "",
        owner_id=row["owner_id"],
        owner_name=row["owner_name"] if "owner_name" in keys else None,
        shared=bool(row["shared"]),
        quantity=qty,
        in_use_qty=in_use_qty,
        available_qty=avail,
        active_projects=active_projects or [],
        unit=row["unit"],
        unit_price=round(float(row["unit_price"]), 2),
        price_source=row["price_source"] if "price_source" in keys else "",
        kit_name=row["kit_name"] if "kit_name" in keys else "",
        supplier=row["supplier"],
        pinout_notes=row["pinout_notes"],
        datasheet_url=row["datasheet_url"],
        manual_count=manual_count,
        tags=json.loads(row["tags"] or "[]"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _fetch_part_row(conn: sqlite3.Connection, part_id: str) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT p.*,
               g.name AS group_name, g.icon AS group_icon,
               u.name AS owner_name
        FROM parts p
        LEFT JOIN groups g ON g.id = p.group_id
        LEFT JOIN users u ON u.id = p.owner_id
        WHERE p.id = ?
        """,
        (part_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="物料不存在")
    return row


def _check_group_exists(conn: sqlite3.Connection, group_id: Optional[str]) -> None:
    if group_id:
        if conn.execute("SELECT 1 FROM groups WHERE id = ?", (group_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="指定的自定义分组不存在")


# ---------- Dashboard ----------

@router.get("/dashboard")
def get_dashboard(user_id: str = "usr_me", scope: str = "team") -> dict[str, Any]:
    uid = effective_user_id(user_id)
    pool = fetch_hardware_pool(scope, uid)
    with db_session() as conn:
        grp_count = conn.execute(
            """
            SELECT COUNT(*) FROM groups
            WHERE owner_id IS NULL
               OR owner_id = ?
               OR owner_id IN (
                   SELECT tm2.user_id FROM team_members tm1
                   JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                   WHERE tm1.user_id = ?
               )
            """,
            (uid, uid),
        ).fetchone()[0]
        active_proj = conn.execute(
            """
            SELECT COUNT(*) FROM projects
            WHERE status != 'disassembled'
              AND (
                  owner_id = ?
                  OR (team_id IS NOT NULL AND team_id IN (SELECT team_id FROM team_members WHERE user_id = ?))
              )
            """,
            (uid, uid),
        ).fetchone()[0]

    total_items = sum(p["quantity"] for p in pool)
    in_use_items = sum(p["in_use_qty"] for p in pool)
    avail_items = sum(p["available_qty"] for p in pool)
    total_val = round(sum(p["quantity"] * p["unit_price"] for p in pool), 2)
    teammate_skus = sum(1 for p in pool if p["owner_id"] != uid)

    return {
        "total_skus": len(pool),
        "total_items": total_items,
        "available_items": avail_items,
        "in_use_items": in_use_items,
        "total_value": total_val,
        "shared_team_skus": teammate_skus,
        "group_count": grp_count,
        "active_projects_count": active_proj,
    }


# ---------- Custom Groups ----------

@router.get("/groups", response_model=list[GroupOut])
def list_groups() -> list[GroupOut]:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT g.*,
                   COUNT(CASE WHEN p.id IS NOT NULL AND (
                       p.owner_id = ?
                       OR (
                           p.shared = 1 AND p.owner_id IN (
                               SELECT tm2.user_id FROM team_members tm1
                               JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                               WHERE tm1.user_id = ?
                           )
                       )
                   ) THEN 1 END) AS part_count
            FROM groups g
            LEFT JOIN parts p ON p.group_id = g.id
            WHERE g.owner_id IS NULL
               OR g.owner_id = ?
               OR g.owner_id IN (
                   SELECT tm2.user_id FROM team_members tm1
                   JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                   WHERE tm1.user_id = ?
               )
            GROUP BY g.id
            ORDER BY g.sort_order ASC, g.created_at ASC
            """,
            (uid, uid, uid, uid),
        ).fetchall()
        return [
            GroupOut(
                id=r["id"],
                name=r["name"],
                icon=r["icon"],
                color=r["color"],
                sort_order=r["sort_order"],
                part_count=r["part_count"],
                created_at=r["created_at"],
            )
            for r in rows
        ]


@router.post("/groups", response_model=GroupOut, status_code=201)
def create_group(payload: GroupCreate) -> GroupOut:
    uid = effective_user_id("usr_me")
    gid = new_id("grp")
    now = utc_now()
    name = payload.name.strip()
    with db_session() as conn:
        if conn.execute("SELECT 1 FROM groups WHERE name = ?", (name,)).fetchone():
            raise HTTPException(status_code=409, detail=f"分组「{name}」已存在")
        max_order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM groups").fetchone()[0]
        conn.execute(
            "INSERT INTO groups (id, name, icon, color, sort_order, owner_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (gid, name, payload.icon.strip() or "📦", payload.color, max_order + 1, uid, now),
        )
        return GroupOut(id=gid, name=name, icon=payload.icon.strip() or "📦", color=payload.color, sort_order=max_order + 1, created_at=now)


@router.put("/groups/reorder")
def reorder_groups(payload: dict[str, Any]) -> dict[str, Any]:
    group_ids = [str(x).strip() for x in (payload.get("group_ids") or []) if str(x).strip()]
    if not group_ids:
        raise HTTPException(status_code=422, detail="分组顺序列表不能为空")
    with db_session() as conn:
        for idx, gid in enumerate(group_ids, start=1):
            conn.execute("UPDATE groups SET sort_order = ? WHERE id = ?", (idx, gid))
    return {"reordered": len(group_ids)}


@router.patch("/groups/{group_id}", response_model=GroupOut)
def update_group(group_id: str, payload: GroupUpdate) -> GroupOut:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="分组不存在")
        if row["owner_id"] and row["owner_id"] != uid:
            raise HTTPException(status_code=403, detail="仅分组创建者本人可以修改此分组")
        name = payload.name.strip() if payload.name is not None else row["name"]
        if name != row["name"] and conn.execute("SELECT 1 FROM groups WHERE name = ? AND id != ?", (name, group_id)).fetchone():
            raise HTTPException(status_code=409, detail=f"分组「{name}」已存在")
        icon = payload.icon.strip() if payload.icon is not None else row["icon"]
        color = payload.color if payload.color is not None else row["color"]
        conn.execute("UPDATE groups SET name = ?, icon = ?, color = ? WHERE id = ?", (name, icon, color, group_id))
        return GroupOut(id=group_id, name=name, icon=icon, color=color, sort_order=row["sort_order"], created_at=row["created_at"])


@router.delete("/groups/{group_id}", status_code=204)
def delete_group(group_id: str) -> Response:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        row = conn.execute("SELECT owner_id FROM groups WHERE id = ?", (group_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="分组不存在")
        if row["owner_id"] and row["owner_id"] != uid:
            raise HTTPException(status_code=403, detail="仅分组创建者本人可以删除此分组")
        conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
    return Response(status_code=204)


# ---------- Parts ----------

@router.get("/parts", response_model=list[PartOut])
def list_parts(
    q: Optional[str] = None,
    group_id: Optional[str] = None,
    user_id: str = "usr_me",
    scope: str = "team",
    only_available: bool = False,
) -> list[PartOut]:
    uid = effective_user_id(user_id)
    with db_session() as conn:
        in_use_map, proj_map = _compute_occupancy_maps(conn)
        manual_counts = _compute_manual_counts(conn)

        sql = """
            SELECT p.*,
                   g.name AS group_name, g.icon AS group_icon,
                   u.name AS owner_name
            FROM parts p
            LEFT JOIN groups g ON g.id = p.group_id
            LEFT JOIN users u ON u.id = p.owner_id
            WHERE 1=1
        """
        params: list[Any] = []
        if scope == "mine":
            sql += " AND p.owner_id = ?"
            params.append(uid)
        else:
            sql += """
                AND (
                    p.owner_id = ?
                    OR (
                        p.shared = 1 AND p.owner_id IN (
                            SELECT tm2.user_id FROM team_members tm1
                            JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                            WHERE tm1.user_id = ?
                        )
                    )
                )
            """
            params.extend([uid, uid])

        if q and q.strip():
            needle = f"%{q.strip().lower()}%"
            sql += """
                AND (
                    LOWER(p.name) LIKE ?
                    OR LOWER(p.model) LIKE ?
                    OR LOWER(p.lcsc_code) LIKE ?
                    OR LOWER(p.pinout_notes) LIKE ?
                    OR LOWER(p.tags) LIKE ?
                    OR LOWER(p.location_note) LIKE ?
                    OR LOWER(COALESCE(p.kit_name, '')) LIKE ?
                    OR LOWER(COALESCE(u.name, '')) LIKE ?
                )
            """
            params.extend([needle, needle, needle, needle, needle, needle, needle, needle])

        if group_id and group_id.strip():
            if group_id == "__ungrouped__":
                sql += " AND p.group_id IS NULL"
            else:
                sql += " AND p.group_id = ?"
                params.append(group_id.strip())

        sql += " ORDER BY p.updated_at DESC"
        rows = conn.execute(sql, params).fetchall()

        parts: list[PartOut] = []
        for r in rows:
            pid = r["id"]
            p_out = row_to_part(r, in_use_map.get(pid, 0), proj_map.get(pid, []), manual_counts.get(pid, 0))
            if only_available and p_out.available_qty <= 0:
                continue
            parts.append(p_out)
        return parts


@router.post("/parts", response_model=PartOut, status_code=201)
def create_part(payload: PartCreate) -> PartOut:
    uid = effective_user_id(payload.owner_id)
    pid = new_id("prt")
    now = utc_now()
    with db_session() as conn:
        _check_group_exists(conn, payload.group_id)
        conn.execute(
            """
            INSERT INTO parts (
                id, name, model, lcsc_code, group_id, package, voltage, location_note,
                owner_id, shared, quantity, unit, unit_price, price_source, kit_name, supplier,
                pinout_notes, datasheet_url, tags, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                payload.name.strip(),
                payload.model.strip(),
                payload.lcsc_code.strip().upper(),
                payload.group_id or None,
                payload.package.strip(),
                payload.voltage.strip(),
                payload.location_note.strip(),
                uid,
                1 if payload.shared else 0,
                payload.quantity,
                payload.unit.strip(),
                round(payload.unit_price, 2),
                payload.price_source.strip(),
                payload.kit_name.strip(),
                payload.supplier.strip(),
                payload.pinout_notes.strip(),
                payload.datasheet_url.strip(),
                json.dumps(payload.tags, ensure_ascii=False),
                now,
                now,
            ),
        )
        if payload.quantity > 0:
            conn.execute(
                """
                INSERT INTO asset_logs (
                    id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                ) VALUES (?, ?, ?, 'in', ?, 0, ?, NULL, '手动入库建档', ?)
                """,
                (new_id("log"), pid, uid, payload.quantity, payload.quantity, now),
            )
        in_use_map, proj_map = _compute_occupancy_maps(conn)
        return row_to_part(_fetch_part_row(conn, pid), in_use_map.get(pid, 0), proj_map.get(pid, []), _count_part_manuals(conn, pid))


@router.post("/parts/by-kit", status_code=201)
def create_kit_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    kit_name = str(payload.get("kit_name") or "").strip()
    if not kit_name:
        raise HTTPException(status_code=422, detail="套装名称不能为空")
    if len(kit_name) > 120:
        raise HTTPException(status_code=422, detail="套装名称不能超过 120 字")

    try:
        total_price = round(max(0.0, float(payload.get("total_price") or 0.0)), 2)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="请输入有效的套装总价")

    shared = 1 if bool(payload.get("shared", True)) else 0
    existing_ids = [str(x).strip() for x in (payload.get("existing_part_ids") or []) if str(x).strip()]
    raw_new_items = [it for it in (payload.get("new_items") or []) if isinstance(it, dict) and str(it.get("name") or "").strip()]

    if not existing_ids and not raw_new_items:
        raise HTTPException(status_code=422, detail="请至少勾选已有硬件或添加 1 项新硬件")

    now = utc_now()
    attached_ids: list[str] = []
    created_ids: list[str] = []

    with db_session() as conn:
        for pid in existing_ids:
            row = conn.execute("SELECT id FROM parts WHERE id = ? AND owner_id = ?", (pid, uid)).fetchone()
            if row is not None:
                conn.execute(
                    "UPDATE parts SET kit_name = ?, shared = ?, updated_at = ? WHERE id = ?",
                    (kit_name, shared, now, pid),
                )
                attached_ids.append(pid)

        for it in raw_new_items:
            pid = new_id("prt")
            name = str(it.get("name") or "").strip()[:120]
            model = str(it.get("model") or "").strip()[:80]
            lcsc_code = str(it.get("lcsc_code") or "").strip().upper()[:32]
            qty = max(1, int(it.get("quantity") or 1))
            try:
                item_price = round(max(0.0, float(it.get("unit_price") or 0.0)), 2)
            except (TypeError, ValueError):
                item_price = 0.0
            gid = str(it.get("group_id") or "").strip() or None
            if gid and conn.execute("SELECT 1 FROM groups WHERE id = ?", (gid,)).fetchone() is None:
                gid = None
            conn.execute(
                """
                INSERT INTO parts (
                    id, name, model, lcsc_code, group_id, package, voltage, location_note,
                    owner_id, shared, quantity, unit, unit_price, price_source, kit_name, supplier,
                    pinout_notes, datasheet_url, tags, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', '', '', ?, ?, ?, '个', ?, '', ?, '', '', '', '[]', ?, ?)
                """,
                (pid, name, model, lcsc_code, gid, uid, shared, qty, item_price, kit_name, now, now),
            )
            conn.execute(
                """
                INSERT INTO asset_logs (
                    id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                ) VALUES (?, ?, ?, 'in', ?, 0, ?, NULL, ?, ?)
                """,
                (new_id("log"), pid, uid, qty, qty, f"新建套装：{kit_name}", now),
            )
            created_ids.append(pid)

        all_ids = attached_ids + created_ids
        if not all_ids:
            raise HTTPException(status_code=400, detail="没有可纳入套装的有效硬件")

        if total_price > 0:
            placeholders = ",".join("?" for _ in all_ids)
            rows = conn.execute(
                f"SELECT id, quantity, unit_price FROM parts WHERE id IN ({placeholders}) ORDER BY created_at ASC, id ASC",
                all_ids,
            ).fetchall()
            weights = [max(0.0, float(r["unit_price"] or 0.0)) * max(1, int(r["quantity"] or 1)) for r in rows]
            total_w = sum(weights)
            if total_w <= 0:
                weights = [float(max(1, int(r["quantity"] or 1))) for r in rows]
                total_w = sum(weights)
            allocated = 0.0
            for idx, r in enumerate(rows):
                qty = max(1, int(r["quantity"] or 1))
                if idx == len(rows) - 1:
                    remain = max(0.0, round(total_price - allocated, 2))
                    unit_p = round(remain / qty, 2)
                else:
                    share = total_price * (weights[idx] / total_w)
                    unit_p = round(share / qty, 2)
                    allocated += unit_p * qty
                conn.execute("UPDATE parts SET unit_price = ?, updated_at = ? WHERE id = ?", (unit_p, now, r["id"]))

    return {
        "kit_name": kit_name,
        "created_count": len(created_ids),
        "created_part_ids": created_ids,
        "attached_count": len(attached_ids),
        "total_price": total_price,
    }


@router.patch("/parts/by-kit")
def update_kit_meta(payload: dict[str, Any]) -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    target_kit = str(payload.get("kit_name") or "").strip()
    if not target_kit:
        raise HTTPException(status_code=422, detail="原套装名称不能为空")

    new_kit_raw = payload.get("new_kit_name")
    final_kit = target_kit
    if new_kit_raw is not None:
        cand = str(new_kit_raw).strip()
        if not cand:
            raise HTTPException(status_code=422, detail="新套装名称不能为空")
        if len(cand) > 120:
            raise HTTPException(status_code=422, detail="套装名称不能超过 120 字")
        final_kit = cand

    has_price = "total_price" in payload and payload["total_price"] is not None
    new_total: float | None = None
    if has_price:
        try:
            new_total = round(max(0.0, float(payload["total_price"])), 2)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="请输入有效的套装总价")

    now = utc_now()
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, quantity, unit_price FROM parts WHERE owner_id = ? AND TRIM(COALESCE(kit_name, '')) = ? ORDER BY created_at ASC, id ASC",
            (uid, target_kit),
        ).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="未找到属于你的该套装硬件")

        if new_total is not None:
            weights = [max(0.0, float(r["unit_price"] or 0.0)) * max(1, int(r["quantity"] or 1)) for r in rows]
            total_weight = sum(weights)
            if total_weight <= 0:
                weights = [float(max(1, int(r["quantity"] or 1))) for r in rows]
                total_weight = sum(weights)

            allocated = 0.0
            for idx, r in enumerate(rows):
                qty = max(1, int(r["quantity"] or 1))
                if idx == len(rows) - 1:
                    remain = max(0.0, round(new_total - allocated, 2))
                    unit_p = round(remain / qty, 2)
                else:
                    share = new_total * (weights[idx] / total_weight)
                    unit_p = round(share / qty, 2)
                    allocated += unit_p * qty
                conn.execute(
                    "UPDATE parts SET kit_name = ?, unit_price = ?, updated_at = ? WHERE id = ?",
                    (final_kit, unit_p, now, r["id"]),
                )
            computed_total = new_total
        else:
            for r in rows:
                conn.execute(
                    "UPDATE parts SET kit_name = ?, updated_at = ? WHERE id = ?",
                    (final_kit, now, r["id"]),
                )
            computed_total = round(sum(float(r["unit_price"] or 0.0) * max(1, int(r["quantity"] or 1)) for r in rows), 2)

    return {"kit_name": final_kit, "updated_count": len(rows), "total_price": computed_total}


@router.patch("/parts/{part_id}", response_model=PartOut)
def update_part(part_id: str, payload: PartUpdate) -> PartOut:
    uid = effective_user_id("usr_me")
    now = utc_now()
    with db_session() as conn:
        row = _fetch_part_row(conn, part_id)
        if row["owner_id"] and row["owner_id"] != uid:
            raise HTTPException(status_code=403, detail="仅硬件物主本人可以编辑此硬件")
        group_id = None if payload.clear_group else (payload.group_id if payload.group_id is not None else row["group_id"])
        _check_group_exists(conn, group_id)

        old_qty = int(row["quantity"])
        new_qty = payload.quantity if payload.quantity is not None else old_qty
        unit_price = round(payload.unit_price, 2) if payload.unit_price is not None else float(row["unit_price"])

        conn.execute(
            """
            UPDATE parts
            SET name = ?, model = ?, lcsc_code = ?, group_id = ?, package = ?, voltage = ?,
                location_note = ?, shared = ?, quantity = ?, unit = ?, unit_price = ?,
                price_source = ?, kit_name = ?, supplier = ?, pinout_notes = ?, datasheet_url = ?, tags = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                payload.name.strip() if payload.name is not None else row["name"],
                payload.model.strip() if payload.model is not None else row["model"],
                payload.lcsc_code.strip().upper() if payload.lcsc_code is not None else row["lcsc_code"],
                group_id,
                payload.package.strip() if payload.package is not None else row["package"],
                payload.voltage.strip() if payload.voltage is not None else row["voltage"],
                payload.location_note.strip() if payload.location_note is not None else row["location_note"],
                (1 if payload.shared else 0) if payload.shared is not None else row["shared"],
                new_qty,
                payload.unit.strip() if payload.unit is not None else row["unit"],
                unit_price,
                payload.price_source.strip() if payload.price_source is not None else (row["price_source"] if "price_source" in set(row.keys()) else ""),
                payload.kit_name.strip() if payload.kit_name is not None else (row["kit_name"] if "kit_name" in set(row.keys()) else ""),
                payload.supplier.strip() if payload.supplier is not None else row["supplier"],
                payload.pinout_notes.strip() if payload.pinout_notes is not None else row["pinout_notes"],
                payload.datasheet_url.strip() if payload.datasheet_url is not None else row["datasheet_url"],
                json.dumps(payload.tags, ensure_ascii=False) if payload.tags is not None else row["tags"],
                now,
                part_id,
            ),
        )
        if new_qty != old_qty:
            conn.execute(
                """
                INSERT INTO asset_logs (
                    id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                ) VALUES (?, ?, ?, 'adjust', ?, ?, ?, NULL, '编辑修改总数量', ?)
                """,
                (new_id("log"), part_id, row["owner_id"], new_qty - old_qty, old_qty, new_qty, now),
            )
        in_use_map, proj_map = _compute_occupancy_maps(conn)
        return row_to_part(_fetch_part_row(conn, part_id), in_use_map.get(part_id, 0), proj_map.get(part_id, []), _count_part_manuals(conn, part_id))


@router.patch("/parts/by-kit/price")
def update_kit_total_price(payload: dict[str, Any]) -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    target_kit = str(payload.get("kit_name") or "").strip()
    if not target_kit:
        raise HTTPException(status_code=422, detail="套装名称不能为空")
    try:
        new_total = round(max(0.0, float(payload.get("total_price"))), 2)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="请输入有效的套装总价")

    now = utc_now()
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, quantity, unit_price FROM parts WHERE owner_id = ? AND TRIM(COALESCE(kit_name, '')) = ? ORDER BY created_at ASC, id ASC",
            (uid, target_kit),
        ).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="未找到属于你的该套装硬件")

        weights = [max(0.0, float(r["unit_price"] or 0.0)) * max(1, int(r["quantity"] or 1)) for r in rows]
        total_weight = sum(weights)
        if total_weight <= 0:
            weights = [float(max(1, int(r["quantity"] or 1))) for r in rows]
            total_weight = sum(weights)

        allocated = 0.0
        for idx, r in enumerate(rows):
            qty = max(1, int(r["quantity"] or 1))
            if idx == len(rows) - 1:
                remain = max(0.0, round(new_total - allocated, 2))
                unit_p = round(remain / qty, 2)
            else:
                share = new_total * (weights[idx] / total_weight)
                unit_p = round(share / qty, 2)
                allocated += unit_p * qty
            conn.execute(
                "UPDATE parts SET unit_price = ?, updated_at = ? WHERE id = ?",
                (unit_p, now, r["id"]),
            )
    return {"kit_name": target_kit, "updated_count": len(rows), "total_price": new_total}


@router.delete("/parts/by-kit")
def delete_parts_by_kit(kit_name: str = Query(..., min_length=1)) -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    target_kit = kit_name.strip()
    if not target_kit:
        raise HTTPException(status_code=422, detail="套装名称不能为空")
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id FROM parts WHERE owner_id = ? AND TRIM(COALESCE(kit_name, '')) = ?",
            (uid, target_kit),
        ).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="未找到属于你的该套装硬件")
        part_ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in part_ids)
        manual_rows = conn.execute(
            f"SELECT stored_name FROM part_manuals WHERE part_id IN ({placeholders})",
            part_ids,
        ).fetchall()
        conn.execute(f"DELETE FROM parts WHERE id IN ({placeholders})", part_ids)
    for mr in manual_rows:
        trash_manual_file(mr["stored_name"])
    return {"kit_name": target_kit, "deleted_count": len(part_ids)}


@router.delete("/parts/{part_id}", status_code=204)
def delete_part(part_id: str) -> Response:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        part_row = _fetch_part_row(conn, part_id)
        if part_row["owner_id"] and part_row["owner_id"] != uid:
            raise HTTPException(status_code=403, detail="仅硬件物主本人可以删除此硬件")
        manual_rows = conn.execute("SELECT stored_name FROM part_manuals WHERE part_id = ?", (part_id,)).fetchall()
        conn.execute("DELETE FROM parts WHERE id = ?", (part_id,))
    for mr in manual_rows:
        trash_manual_file(mr["stored_name"])
    return Response(status_code=204)


@router.post("/parts/{part_id}/stock", response_model=PartOut)
def adjust_stock(part_id: str, payload: StockAdjustRequest) -> PartOut:
    uid = effective_user_id(payload.actor_id)
    now = utc_now()
    with db_session() as conn:
        row = _fetch_part_row(conn, part_id)
        if row["owner_id"] and row["owner_id"] != uid:
            raise HTTPException(status_code=403, detail="仅硬件物主本人可以调整此硬件库存")
        before_qty = int(row["quantity"])

        if payload.change_type == "in":
            if payload.amount <= 0:
                raise HTTPException(status_code=422, detail="入库数量必须大于 0")
            after_qty = before_qty + payload.amount
            delta = payload.amount
            default_note = "追加购买入库"
        elif payload.change_type == "scrap":
            if payload.amount <= 0:
                raise HTTPException(status_code=422, detail="报废数量必须大于 0")
            if before_qty < payload.amount:
                raise HTTPException(status_code=400, detail=f"总库存不足：当前仅余 {before_qty} {row['unit']}")
            after_qty = before_qty - payload.amount
            delta = -payload.amount
            default_note = "调试烧毁/损耗报废"
        else:
            after_qty = payload.amount
            delta = after_qty - before_qty
            default_note = "资产盘点校准"

        new_price = round(payload.unit_price, 2) if payload.unit_price is not None else float(row["unit_price"])
        conn.execute("UPDATE parts SET quantity = ?, unit_price = ?, updated_at = ? WHERE id = ?", (after_qty, new_price, now, part_id))
        conn.execute(
            """
            INSERT INTO asset_logs (
                id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (new_id("log"), part_id, uid, payload.change_type, delta, before_qty, after_qty, payload.note.strip() or default_note, now),
        )
        in_use_map, proj_map = _compute_occupancy_maps(conn)
        return row_to_part(_fetch_part_row(conn, part_id), in_use_map.get(part_id, 0), proj_map.get(part_id, []), _count_part_manuals(conn, part_id))


@router.get("/asset-logs", response_model=list[AssetLogOut])
def list_asset_logs(
    part_id: Optional[str] = None,
    change_type: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AssetLogOut]:
    uid = effective_user_id("usr_me")
    sql = """
        SELECT s.*, p.name AS part_name, p.model AS part_model,
               u.name AS actor_name, pr.name AS project_name
        FROM asset_logs s
        JOIN parts p ON p.id = s.part_id
        LEFT JOIN users u ON u.id = s.actor_id
        LEFT JOIN projects pr ON pr.id = s.project_id
        WHERE (
            p.owner_id = ?
            OR (
                p.shared = 1 AND p.owner_id IN (
                    SELECT tm2.user_id FROM team_members tm1
                    JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                    WHERE tm1.user_id = ?
                )
            )
        )
    """
    params: list[Any] = [uid, uid]
    if part_id:
        sql += " AND s.part_id = ?"
        params.append(part_id)
    if change_type and change_type.strip():
        sql += " AND s.change_type = ?"
        params.append(change_type.strip())
    sql += " ORDER BY s.created_at DESC, s.rowid DESC LIMIT ?"
    params.append(limit)

    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [
            AssetLogOut(
                id=r["id"],
                part_id=r["part_id"],
                part_name=r["part_name"],
                part_model=r["part_model"],
                actor_name=r["actor_name"],
                change_type=r["change_type"],
                delta=r["delta"],
                before_qty=r["before_qty"],
                after_qty=r["after_qty"],
                project_id=r["project_id"],
                project_name=r["project_name"],
                note=r["note"],
                created_at=r["created_at"],
            )
            for r in rows
        ]


@router.get("/lcsc/price")
def get_lcsc_price(q: str = Query(..., min_length=1, max_length=100), online: bool = True) -> dict[str, Any]:
    return lookup_lcsc_price(q, try_online=online)


# ---------- Hardware Manuals (Local Upload & Preview) ----------

def _row_to_manual(r: sqlite3.Row) -> PartManualOut:
    keys = set(r.keys())
    return PartManualOut(
        id=r["id"],
        part_id=r["part_id"],
        title=r["title"],
        filename=r["filename"],
        content_type=r["content_type"],
        file_size=int(r["file_size"]),
        uploaded_by=r["uploaded_by"],
        uploaded_by_name=r["uploaded_by_name"] if "uploaded_by_name" in keys else None,
        url=f"/api/manuals/{r['id']}/file",
        created_at=r["created_at"],
    )


@router.get("/parts/{part_id}/manuals", response_model=list[PartManualOut])
def list_part_manuals(part_id: str) -> list[PartManualOut]:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        part_row = _fetch_part_row(conn, part_id)
        if not can_view_part(conn, uid, part_row):
            raise HTTPException(status_code=403, detail="仅硬件物主或同队队友可以查看此硬件手册")
        rows = conn.execute(
            """
            SELECT m.*, u.name AS uploaded_by_name
            FROM part_manuals m
            LEFT JOIN users u ON u.id = m.uploaded_by
            WHERE m.part_id = ?
            ORDER BY m.created_at DESC, m.rowid DESC
            """,
            (part_id,),
        ).fetchall()
        return [_row_to_manual(r) for r in rows]


@router.post("/parts/{part_id}/manuals", response_model=PartManualOut, status_code=201)
async def upload_part_manual(
    part_id: str,
    request: Request,
    filename: str = Query(..., min_length=1, max_length=255),
    title: str = Query(default="", max_length=120),
    uploaded_by: str = Query(default="usr_me"),
) -> PartManualOut:
    uid = effective_user_id(uploaded_by)
    clean_name = Path(filename.strip()).name
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_MANUAL_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件格式 ({ext or '无后缀'})，仅支持 PDF、图片 (PNG/JPG/WebP/GIF) 或 Markdown/TXT",
        )

    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(data) > MAX_MANUAL_BYTES:
        raise HTTPException(status_code=413, detail="手册文件过大，单个文件请不超过 25 MB")

    manual_id = new_id("man")
    stored_name = f"{manual_id}{ext}"
    content_type = MANUAL_CONTENT_TYPES.get(ext) or mimetypes.guess_type(clean_name)[0] or "application/octet-stream"
    display_title = title.strip() or Path(clean_name).stem or clean_name
    now = utc_now()

    manuals_dir = get_manuals_dir()
    manuals_dir.mkdir(parents=True, exist_ok=True)
    file_path = manuals_dir / stored_name

    with db_session() as conn:
        part_row = _fetch_part_row(conn, part_id)
        if part_row["owner_id"] and uid != part_row["owner_id"]:
            raise HTTPException(status_code=403, detail="仅硬件物主本人可以上传该硬件的手册")
        uploader_id = uid if conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() else None
        file_path.write_bytes(data)
        conn.execute(
            """
            INSERT INTO part_manuals (
                id, part_id, title, filename, stored_name, content_type, file_size, uploaded_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (manual_id, part_id, display_title, clean_name, stored_name, content_type, len(data), uploader_id, now),
        )
        row = conn.execute(
            """
            SELECT m.*, u.name AS uploaded_by_name
            FROM part_manuals m
            LEFT JOIN users u ON u.id = m.uploaded_by
            WHERE m.id = ?
            """,
            (manual_id,),
        ).fetchone()
        return _row_to_manual(row)


@router.get("/manuals/{manual_id}/file")
def get_manual_file(manual_id: str, download: bool = False) -> FileResponse:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT m.*, p.owner_id, p.shared
            FROM part_manuals m
            JOIN parts p ON p.id = m.part_id
            WHERE m.id = ?
            """,
            (manual_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="手册记录不存在")
        if not can_view_part(conn, uid, row):
            raise HTTPException(status_code=403, detail="仅硬件物主或同队队友可以查看或下载此硬件手册")

    file_path = get_manuals_dir() / row["stored_name"]
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="本地手册文件已丢失")

    disposition = "attachment" if download else "inline"
    headers = {"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(row['filename'])}"}
    return FileResponse(path=str(file_path), media_type=row["content_type"], headers=headers)


@router.delete("/manuals/{manual_id}", status_code=204)
def delete_manual(manual_id: str, actor_id: str = Query(default="usr_me")) -> Response:
    uid = effective_user_id(actor_id)
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT m.stored_name, p.owner_id
            FROM part_manuals m
            JOIN parts p ON p.id = m.part_id
            WHERE m.id = ?
            """,
            (manual_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="手册记录不存在")
        if row["owner_id"] and uid != row["owner_id"]:
            raise HTTPException(status_code=403, detail="仅硬件物主本人可以删除该硬件的手册")
        conn.execute("DELETE FROM part_manuals WHERE id = ?", (manual_id,))
    trash_manual_file(row["stored_name"])
    return Response(status_code=204)
