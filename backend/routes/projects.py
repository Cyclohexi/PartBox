"""项目 BOM 管理、空闲复用核算、装配占用与一键拆机归库路由（V2）。"""

from __future__ import annotations

import csv
import io
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response

from backend.auth import effective_user_id, is_trust_actor_mode
from backend.database import can_view_part, db_session, is_same_team, new_id, utc_now
from backend.routes.inventory import _compute_occupancy_maps
from backend.schemas import (
    BOMItemCreate,
    BOMItemOut,
    BOMItemUpdate,
    ProjectAssembleRequest,
    ProjectCreate,
    ProjectDetailOut,
    ProjectOut,
    ProjectSummaryOut,
    ProjectUpdate,
)

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _require_project(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return row


def _require_accessible_project(conn: sqlite3.Connection, project_id: str, uid: str) -> sqlite3.Row:
    row = _require_project(conn, project_id)
    if row["owner_id"] == uid:
        return row
    if row["owner_id"] and is_same_team(conn, uid, row["owner_id"]):
        return row
    if row["team_id"]:
        in_team = conn.execute(
            "SELECT 1 FROM team_members WHERE team_id = ? AND user_id = ?",
            (row["team_id"], uid),
        ).fetchone()
        if in_team is not None:
            return row
    raise HTTPException(status_code=403, detail="无权访问或操作非本人及非本小队的项目")


def _build_bom_detail(conn: sqlite3.Connection, project_row: sqlite3.Row) -> ProjectDetailOut:
    in_use_map, _ = _compute_occupancy_maps(conn)
    rows = conn.execute(
        """
        SELECT b.*,
               p.quantity AS total_stock_qty,
               p.unit_price AS live_unit_price,
               p.lcsc_code AS live_lcsc_code,
               p.location_note AS location_note,
               u.name AS owner_name
        FROM bom_items b
        LEFT JOIN parts p ON p.id = b.part_id
        LEFT JOIN users u ON u.id = p.owner_id
        WHERE b.project_id = ?
        ORDER BY b.created_at ASC
        """,
        (project_row["id"],),
    ).fetchall()

    items: list[BOMItemOut] = []
    assembled_types = 0
    reusable_types = 0
    shortage_types = 0
    est_restock = 0.0

    for r in rows:
        req_qty = int(r["required_qty"])
        alloc_qty = int(r["allocated_qty"])
        remaining_need = max(0, req_qty - alloc_qty)
        has_part = r["part_id"] is not None and r["total_stock_qty"] is not None
        total_stock = int(r["total_stock_qty"]) if has_part else 0
        # 其余项目和本项目当前已占用的全部数量之外的空闲可用数
        occupied_total = in_use_map.get(r["part_id"], 0) if has_part else 0
        avail_qty = max(0, total_stock - occupied_total) if has_part else 0
        shortage_qty = max(0, remaining_need - avail_qty) if has_part else remaining_need

        price = float(r["live_unit_price"]) if (has_part and float(r["live_unit_price"]) > 0) else float(r["estimated_price"])
        lcsc_code = r["lcsc_code"] or (r["live_lcsc_code"] if has_part and r["live_lcsc_code"] else "")
        shortage_cost = round(shortage_qty * price, 2)

        if remaining_need == 0:
            status = "assembled"
            assembled_types += 1
        elif not has_part:
            status = "missing"
            shortage_types += 1
        elif shortage_qty == 0:
            status = "reusable"
            reusable_types += 1
        else:
            status = "shortage"
            shortage_types += 1

        est_restock += shortage_cost
        items.append(
            BOMItemOut(
                id=r["id"],
                project_id=r["project_id"],
                part_id=r["part_id"],
                part_name=r["part_name"],
                model_spec=r["model_spec"],
                lcsc_code=lcsc_code,
                required_qty=req_qty,
                allocated_qty=alloc_qty,
                remaining_need=remaining_need,
                total_stock_qty=total_stock,
                available_qty=avail_qty,
                shortage_qty=shortage_qty,
                owner_name=r["owner_name"] if has_part else None,
                location_note=r["location_note"] if has_part else None,
                estimated_price=round(price, 2),
                shortage_cost=shortage_cost,
                status=status,
                note=r["note"],
                created_at=r["created_at"],
            )
        )

    proj_out = ProjectOut(
        id=project_row["id"],
        name=project_row["name"],
        status=project_row["status"],
        description=project_row["description"],
        owner_id=project_row["owner_id"],
        team_id=project_row["team_id"],
        created_at=project_row["created_at"],
        updated_at=project_row["updated_at"],
        bom_count=len(items),
        shortage_count=shortage_types,
    )
    summary = ProjectSummaryOut(
        total_required_types=len(items),
        assembled_types=assembled_types,
        reusable_types=reusable_types,
        shortage_types=shortage_types,
        estimated_restock_cost=round(est_restock, 2),
    )
    return ProjectDetailOut(project=proj_out, items=items, summary=summary)


@router.get("", response_model=list[ProjectOut])
def list_projects() -> list[ProjectOut]:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT * FROM projects
            WHERE owner_id = ?
               OR (team_id IS NOT NULL AND team_id IN (SELECT team_id FROM team_members WHERE user_id = ?))
               OR owner_id IN (
                    SELECT tm2.user_id FROM team_members tm1
                    JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                    WHERE tm1.user_id = ?
               )
            ORDER BY updated_at DESC
            """,
            (uid, uid, uid),
        ).fetchall()
        return [_build_bom_detail(conn, r).project for r in rows]


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(payload: ProjectCreate) -> ProjectOut:
    uid = effective_user_id(payload.owner_id)
    pid = new_id("prj")
    now = utc_now()
    with db_session() as conn:
        team_id = payload.team_id
        if not is_trust_actor_mode():
            if team_id:
                ok = conn.execute(
                    "SELECT 1 FROM team_members WHERE team_id = ? AND user_id = ?",
                    (team_id, uid),
                ).fetchone()
                if ok is None:
                    team_id = None
            if team_id is None:
                trow = conn.execute(
                    "SELECT team_id FROM team_members WHERE user_id = ? ORDER BY joined_at ASC LIMIT 1",
                    (uid,),
                ).fetchone()
                team_id = trow["team_id"] if trow else None
        conn.execute(
            "INSERT INTO projects (id, name, status, description, owner_id, team_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, payload.name.strip(), payload.status, payload.description.strip(), uid, team_id, now, now),
        )
        return _build_bom_detail(conn, _require_project(conn, pid)).project


@router.get("/{project_id}", response_model=ProjectDetailOut)
def get_project_detail(project_id: str) -> ProjectDetailOut:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        return _build_bom_detail(conn, _require_accessible_project(conn, project_id, uid))


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, payload: ProjectUpdate) -> ProjectOut:
    uid = effective_user_id("usr_me")
    now = utc_now()
    with db_session() as conn:
        row = _require_accessible_project(conn, project_id, uid)
        name = payload.name.strip() if payload.name is not None else row["name"]
        status = payload.status if payload.status is not None else row["status"]
        desc = payload.description.strip() if payload.description is not None else row["description"]
        conn.execute("UPDATE projects SET name = ?, status = ?, description = ?, updated_at = ? WHERE id = ?", (name, status, desc, now, project_id))
        return _build_bom_detail(conn, _require_project(conn, project_id)).project


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: str) -> Response:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        _require_accessible_project(conn, project_id, uid)
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    return Response(status_code=204)


@router.post("/{project_id}/bom", response_model=ProjectDetailOut, status_code=201)
def add_bom_item(project_id: str, payload: BOMItemCreate) -> ProjectDetailOut:
    uid = effective_user_id("usr_me")
    now = utc_now()
    with db_session() as conn:
        _require_accessible_project(conn, project_id, uid)
        part_id = payload.part_id or None
        part_name = payload.part_name.strip()
        model_spec = payload.model_spec.strip()
        lcsc_code = payload.lcsc_code.strip().upper()
        est_price = round(payload.estimated_price, 2)

        if part_id:
            part = conn.execute("SELECT * FROM parts WHERE id = ?", (part_id,)).fetchone()
            if part is None:
                raise HTTPException(status_code=404, detail="关联库存物料不存在")
            if not can_view_part(conn, uid, part):
                raise HTTPException(status_code=403, detail="无权引用非本人及非本小队的硬件")
            part_name = part["name"]
            if not model_spec:
                model_spec = part["model"]
            if not lcsc_code:
                lcsc_code = part["lcsc_code"]
            if est_price == 0.0:
                est_price = float(part["unit_price"])

        conn.execute(
            """
            INSERT INTO bom_items (
                id, project_id, part_id, part_name, model_spec, lcsc_code, required_qty, allocated_qty, estimated_price, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (new_id("bom"), project_id, part_id, part_name, model_spec, lcsc_code, payload.required_qty, est_price, payload.note.strip(), now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return _build_bom_detail(conn, _require_project(conn, project_id))


@router.patch("/bom/{item_id}", response_model=ProjectDetailOut)
def update_bom_item(item_id: str, payload: BOMItemUpdate) -> ProjectDetailOut:
    uid = effective_user_id("usr_me")
    now = utc_now()
    with db_session() as conn:
        row = conn.execute("SELECT * FROM bom_items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="BOM 条目不存在")
        _require_accessible_project(conn, row["project_id"], uid)

        part_id = None if payload.unlink_part else (payload.part_id if payload.part_id is not None else row["part_id"])
        part_name = payload.part_name.strip() if payload.part_name is not None else row["part_name"]
        model_spec = payload.model_spec.strip() if payload.model_spec is not None else row["model_spec"]
        lcsc_code = payload.lcsc_code.strip().upper() if payload.lcsc_code is not None else row["lcsc_code"]
        if payload.part_id and not payload.unlink_part:
            part = conn.execute("SELECT * FROM parts WHERE id = ?", (payload.part_id,)).fetchone()
            if part is None:
                raise HTTPException(status_code=404, detail="关联库存物料不存在")
            if not can_view_part(conn, uid, part):
                raise HTTPException(status_code=403, detail="无权引用非本人及非本小队的硬件")
            if payload.part_name is None:
                part_name = part["name"]
            if payload.model_spec is None:
                model_spec = part["model"]
            if payload.lcsc_code is None:
                lcsc_code = part["lcsc_code"]

        req_qty = payload.required_qty if payload.required_qty is not None else row["required_qty"]
        est_price = round(payload.estimated_price, 2) if payload.estimated_price is not None else row["estimated_price"]
        note = payload.note.strip() if payload.note is not None else row["note"]

        conn.execute(
            """
            UPDATE bom_items
            SET part_id = ?, part_name = ?, model_spec = ?, lcsc_code = ?, required_qty = ?, estimated_price = ?, note = ?
            WHERE id = ?
            """,
            (part_id, part_name, model_spec, lcsc_code, req_qty, est_price, note, item_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, row["project_id"]))
        return _build_bom_detail(conn, _require_project(conn, row["project_id"]))


@router.delete("/bom/{item_id}", response_model=ProjectDetailOut)
def delete_bom_item(item_id: str) -> ProjectDetailOut:
    uid = effective_user_id("usr_me")
    now = utc_now()
    with db_session() as conn:
        row = conn.execute("SELECT * FROM bom_items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="BOM 条目不存在")
        project_id = row["project_id"]
        _require_accessible_project(conn, project_id, uid)
        conn.execute("DELETE FROM bom_items WHERE id = ?", (item_id,))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return _build_bom_detail(conn, _require_project(conn, project_id))


@router.post("/{project_id}/assemble")
def assemble_project_bom(project_id: str, payload: ProjectAssembleRequest) -> dict[str, Any]:
    """装配占用：锁定空闲硬件用于当前项目，但绝不扣减总库存数量（做完可一键拆机归库）。"""
    uid = effective_user_id(payload.actor_id)
    now = utc_now()
    assembled: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    with db_session() as conn:
        proj = _require_accessible_project(conn, project_id, uid)
        detail = _build_bom_detail(conn, proj)

        if not payload.allow_partial and detail.summary.shortage_types > 0:
            raise HTTPException(status_code=400, detail="存在缺料或被占用的器件，无法完整装配")

        for item in detail.items:
            if item.remaining_need <= 0:
                continue
            if not item.part_id or item.available_qty <= 0:
                skipped.append({"part_name": item.part_name, "reason": "未建档或当前空闲为 0"})
                continue

            alloc = min(item.remaining_need, item.available_qty)
            part_row = conn.execute("SELECT quantity FROM parts WHERE id = ?", (item.part_id,)).fetchone()
            total_qty = int(part_row["quantity"])

            conn.execute(
                "UPDATE bom_items SET allocated_qty = allocated_qty + ? WHERE id = ?",
                (alloc, item.id),
            )
            conn.execute(
                """
                INSERT INTO asset_logs (
                    id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                ) VALUES (?, ?, ?, 'assemble', 0, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("log"),
                    item.part_id,
                    uid,
                    total_qty,
                    total_qty,
                    project_id,
                    payload.note.strip() or f"装配占用 {alloc} 件至「{proj['name']}」（不扣总资产）",
                    now,
                ),
            )
            assembled.append({"part_name": item.part_name, "assembled_qty": alloc})

        conn.execute("UPDATE projects SET status = 'active', updated_at = ? WHERE id = ?", (now, project_id))
        updated_detail = _build_bom_detail(conn, _require_project(conn, project_id))

    return {
        "assembled_items": assembled,
        "skipped_items": skipped,
        "detail": updated_detail.model_dump(),
    }


@router.post("/{project_id}/disassemble")
def disassemble_project_bom(project_id: str, actor_id: str = "usr_me") -> dict[str, Any]:
    """完结并一键拆机回库：将本项目占用的全部硬件释放回空闲可用状态。"""
    uid = effective_user_id(actor_id)
    now = utc_now()
    released: list[dict[str, Any]] = []

    with db_session() as conn:
        _require_accessible_project(conn, project_id, uid)
        rows = conn.execute(
            """
            SELECT b.*, p.quantity AS total_qty
            FROM bom_items b
            LEFT JOIN parts p ON p.id = b.part_id
            WHERE b.project_id = ? AND b.allocated_qty > 0
            """,
            (project_id,),
        ).fetchall()

        for r in rows:
            alloc = int(r["allocated_qty"])
            conn.execute("UPDATE bom_items SET allocated_qty = 0 WHERE id = ?", (r["id"],))
            if r["part_id"]:
                total_qty = int(r["total_qty"] or 0)
                conn.execute(
                    """
                    INSERT INTO asset_logs (
                        id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                    ) VALUES (?, ?, ?, 'disassemble', 0, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("log"),
                        r["part_id"],
                        uid,
                        total_qty,
                        total_qty,
                        project_id,
                        f"项目拆机归库，释放 {alloc} 件回空闲池",
                        now,
                    ),
                )
            released.append({"part_name": r["part_name"], "released_qty": alloc})

        conn.execute("UPDATE projects SET status = 'disassembled', updated_at = ? WHERE id = ?", (now, project_id))
        updated_detail = _build_bom_detail(conn, _require_project(conn, project_id))

    return {
        "released_items": released,
        "detail": updated_detail.model_dump(),
    }


@router.get("/{project_id}/export-shortage")
def export_shortage_list(
    project_id: str,
    format: str = Query(default="md", pattern="^(md|csv)$"),
) -> Response:
    uid = effective_user_id("usr_me")
    with db_session() as conn:
        proj = _require_accessible_project(conn, project_id, uid)
        detail = _build_bom_detail(conn, proj)

    shortages = [it for it in detail.items if it.shortage_qty > 0]

    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["项目名称", "器件名称", "规格型号", "立创编号", "需求总量", "已装配", "空闲可用", "需补采购量", "立创参考单价(元)", "预估小计(元)", "备注"])
        for it in shortages:
            writer.writerow([
                detail.project.name,
                it.part_name,
                it.model_spec,
                it.lcsc_code,
                it.required_qty,
                it.allocated_qty,
                it.available_qty,
                it.shortage_qty,
                it.estimated_price,
                it.shortage_cost,
                it.note,
            ])
        return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8")

    lines = [
        f"# 缺料采购单：{detail.project.name}",
        "",
        f"- 缺料种数：{len(shortages)} 种",
        f"- 预估补货总预算：**¥{detail.summary.estimated_restock_cost:.2f}**",
        "",
    ]
    if not shortages:
        lines.append("> 当前项目全部所需器件在个人/团队空闲池中均已齐备，无需额外购买。")
    else:
        lines.extend([
            "| 器件名称 | 规格型号 | 立创编号 | 需求 | 已装配 | 空闲可用 | **需采购** | 参考单价 | 小计 | 备注 |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---|",
        ])
        for it in shortages:
            lines.append(
                f"| {it.part_name} | {it.model_spec or '-'} | {it.lcsc_code or '-'} | {it.required_qty} | {it.allocated_qty} | "
                f"{it.available_qty} | **{it.shortage_qty}** | ¥{it.estimated_price:.2f} | ¥{it.shortage_cost:.2f} | {it.note or '-'} |"
            )

    return Response(content="\n".join(lines) + "\n", media_type="text/markdown; charset=utf-8")
