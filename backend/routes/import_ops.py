"""订单/BOM 文本解析与批量入库路由（V2：支持自定义分组映射、立创编号与共享归属）。"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter

from backend.auth import effective_user_id
from backend.database import db_session, new_id, utc_now
from backend.kits import list_builtin_kits, resolve_hardware_kit
from backend.parser import parse_order_text
from backend.schemas import ImportCommitRequest, ImportParseRequest, KitResolveRequest, ParsedPartItem

router = APIRouter(prefix="/api/import", tags=["import"])


def _norm(text: str) -> str:
    return re.sub(r"[\s_\-（）()\[\]【】]+", "", (text or "").lower())


def _row_kit_name(row: Any) -> str:
    try:
        keys = set(row.keys())
    except Exception:
        keys = set()
    if "kit_name" in keys:
        return str(row["kit_name"] or "").strip()
    return ""


def _match_in_candidates(candidates: list[Any], n_name: str, n_model: str, n_lcsc: str) -> Any | None:
    for r in candidates:
        if n_lcsc and r["lcsc_code"] and n_lcsc == r["lcsc_code"].upper():
            return r
    for r in candidates:
        r_model = _norm(r["model"])
        if n_model and r_model and n_model == r_model:
            return r
    for r in candidates:
        r_name = _norm(r["name"])
        if n_name and r_name and (n_name == r_name or (len(n_name) >= 4 and (n_name in r_name or r_name in n_name))):
            return r
    return None


def _find_existing_part(
    existing_rows: list[Any],
    name: str,
    model: str,
    lcsc_code: str = "",
    kit_name: str = "",
) -> Any | None:
    n_name = _norm(name)
    n_model = _norm(model)
    n_lcsc = (lcsc_code or "").strip().upper()
    in_kit = (kit_name or "").strip()

    if in_kit:
        # 严格隔离不同套装：先匹配同套装，再允许匹配散件；绝不跨套装合并
        same_kit = [r for r in existing_rows if _row_kit_name(r) == in_kit]
        hit = _match_in_candidates(same_kit, n_name, n_model, n_lcsc)
        if hit is not None:
            return hit
        standalone = [r for r in existing_rows if not _row_kit_name(r)]
        return _match_in_candidates(standalone, n_name, n_model, n_lcsc)

    # 散件导入：优先匹配散件，其次兼容已有条目
    standalone = [r for r in existing_rows if not _row_kit_name(r)]
    hit = _match_in_candidates(standalone, n_name, n_model, n_lcsc)
    if hit is not None:
        return hit
    return _match_in_candidates(existing_rows, n_name, n_model, n_lcsc)


def _enrich_with_existing_parts(
    conn: Any, uid: str, raw_items: list[dict[str, Any]], default_kit_name: str = ""
) -> tuple[list[dict[str, Any]], int]:
    existing_rows = conn.execute(
        "SELECT id, name, model, lcsc_code, kit_name, quantity FROM parts WHERE owner_id = ?",
        (uid,),
    ).fetchall()
    enriched: list[dict[str, Any]] = []
    matched_count = 0
    for item in raw_items:
        row_item = dict(item)
        eff_kit = str(row_item.get("kit_name") or default_kit_name or "").strip()
        match = _find_existing_part(
            existing_rows,
            row_item["name"],
            row_item.get("model", ""),
            row_item.get("lcsc_code", ""),
            kit_name=eff_kit,
        )
        if match is not None:
            matched_count += 1
            row_item["matched_part_id"] = match["id"]
            row_item["matched_part_name"] = match["name"]
            row_item["matched_current_qty"] = match["quantity"]
        else:
            row_item["matched_part_id"] = None
            row_item["matched_part_name"] = None
            row_item["matched_current_qty"] = None
        enriched.append(ParsedPartItem(**row_item).model_dump())
    return enriched, matched_count


@router.post("/parse")
def parse_raw_order(payload: ImportParseRequest) -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    parsed = parse_order_text(payload.raw_text)
    with db_session() as conn:
        enriched, matched_count = _enrich_with_existing_parts(conn, uid, parsed)

    return {
        "items": enriched,
        "matched_existing_count": matched_count,
    }


@router.get("/kits")
def get_builtin_kits() -> dict[str, Any]:
    return {"kits": list_builtin_kits()}


@router.post("/kit-resolve")
async def resolve_kit(payload: KitResolveRequest) -> dict[str, Any]:
    uid = effective_user_id("usr_me")
    res = await resolve_hardware_kit(
        kit_id=payload.kit_id,
        query=payload.query,
        paid_price=payload.paid_price,
        use_ai=payload.use_ai,
        user_id=uid,
    )
    with db_session() as conn:
        enriched, matched_count = _enrich_with_existing_parts(
            conn, uid, res["items"], default_kit_name=str(res.get("kit_name") or "")
        )
    res["items"] = enriched
    res["matched_existing_count"] = matched_count
    return res


@router.post("/commit")
def commit_import(payload: ImportCommitRequest) -> dict[str, Any]:
    uid = effective_user_id(payload.owner_id)
    now = utc_now()
    created_count = 0
    merged_count = 0
    total_added_qty = 0

    with db_session() as conn:
        existing_rows = conn.execute("SELECT * FROM parts WHERE owner_id = ?", (uid,)).fetchall()
        group_map = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM groups").fetchall()}

        for item in payload.items:
            eff_kit = item.kit_name.strip() or payload.kit_name.strip()
            target = None
            if payload.merge_existing:
                if item.matched_part_id:
                    cand = conn.execute("SELECT * FROM parts WHERE id = ? AND owner_id = ?", (item.matched_part_id, uid)).fetchone()
                    if cand is not None:
                        cand_kit = _row_kit_name(cand)
                        if not (eff_kit and cand_kit and eff_kit != cand_kit):
                            target = cand
                if target is None:
                    target = _find_existing_part(existing_rows, item.name, item.model, item.lcsc_code, kit_name=eff_kit)

            if target is not None:
                before_qty = int(target["quantity"])
                after_qty = before_qty + item.quantity
                price = round(item.unit_price, 2) if item.unit_price > 0 else float(target["unit_price"])
                price_source = item.price_source.strip() or target["price_source"]
                # 若原记录已有套装归属，保留原值不被覆盖；仅当原值为空时补填
                kit_name = _row_kit_name(target) or eff_kit
                supplier = payload.supplier.strip() or target["supplier"]
                location_note = target["location_note"] or payload.location_note.strip()
                lcsc = target["lcsc_code"] or item.lcsc_code.strip().upper()

                conn.execute(
                    "UPDATE parts SET quantity = ?, unit_price = ?, price_source = ?, kit_name = ?, supplier = ?, location_note = ?, lcsc_code = ?, updated_at = ? WHERE id = ?",
                    (after_qty, price, price_source, kit_name, supplier, location_note, lcsc, now, target["id"]),
                )
                conn.execute(
                    """
                    INSERT INTO asset_logs (
                        id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                    ) VALUES (?, ?, ?, 'in', ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        new_id("log"),
                        target["id"],
                        uid,
                        item.quantity,
                        before_qty,
                        after_qty,
                        payload.note.strip() or "批量订单合并累加",
                        now,
                    ),
                )
                merged_count += 1
                total_added_qty += item.quantity
                existing_rows = conn.execute("SELECT * FROM parts WHERE owner_id = ?", (uid,)).fetchall()
            else:
                pid = new_id("prt")
                price = round(item.unit_price, 2)
                gid = group_map.get(item.group_name)
                if gid is None and item.group_name and item.group_name != "其他":
                    # 若解析出新自定义分组名则自动创建，保证分组高度自由
                    gid = new_id("grp")
                    max_o = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM groups").fetchone()[0]
                    conn.execute(
                        "INSERT INTO groups (id, name, icon, color, sort_order, owner_id, created_at) VALUES (?, ?, '📦', 'slate', ?, ?, ?)",
                        (gid, item.group_name.strip(), max_o + 1, uid, now),
                    )
                    group_map[item.group_name] = gid

                conn.execute(
                    """
                    INSERT INTO parts (
                        id, name, model, lcsc_code, group_id, package, voltage, location_note,
                        owner_id, shared, quantity, unit, unit_price, price_source, kit_name, supplier,
                        pinout_notes, datasheet_url, tags, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?)
                    """,
                    (
                        pid,
                        item.name.strip(),
                        item.model.strip(),
                        item.lcsc_code.strip().upper(),
                        gid,
                        item.package.strip(),
                        item.voltage.strip(),
                        payload.location_note.strip(),
                        uid,
                        1 if payload.shared else 0,
                        item.quantity,
                        item.unit.strip(),
                        price,
                        item.price_source.strip() or ("立创商城" if item.lcsc_code.strip() else ""),
                        item.kit_name.strip() or payload.kit_name.strip(),
                        payload.supplier.strip(),
                        json.dumps([item.group_name], ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO asset_logs (
                        id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                    ) VALUES (?, ?, ?, 'in', ?, 0, ?, NULL, ?, ?)
                    """,
                    (
                        new_id("log"),
                        pid,
                        uid,
                        item.quantity,
                        item.quantity,
                        payload.note.strip() or "批量订单新建入库",
                        now,
                    ),
                )
                created_count += 1
                total_added_qty += item.quantity
                existing_rows = conn.execute("SELECT * FROM parts WHERE owner_id = ?", (uid,)).fetchall()

    return {
        "created_count": created_count,
        "merged_count": merged_count,
        "total_added_qty": total_added_qty,
    }
