"""PartBox 精简版 MCP 核心工具集（仅保留「读取硬件」与「写入硬件」2 个核心工具）。

1. read_hardware_inventory:
   接入写代码 / 方案设计 Agent，实时读取个人或电赛小队可用硬件清单与数据手册链接。
2. ingest_hardware_to_vps:
   根据本地硬件文档/资料夹/套装解析整理内容，先由 Agent 引导用户提问确认，再一键推送到 VPS。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

from backend.ai_advisor import fetch_hardware_pool
from backend.database import db_session, init_db
from backend.folder_scanner import (
    parse_datasheet_file,
    push_hardware_to_partbox,
    scan_hardware_folder,
)
from backend.kits import resolve_hardware_kit as resolve_kit_async
from backend.parser import parse_order_text

DEFAULT_REMOTE_URL = "http://127.0.0.1:8000"

MCP_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "read_hardware_inventory",
        "description": (
            "【读取硬件】接入你写代码/做方案的 Agent，查看当前个人与电赛小队有哪些硬件可以直接调用。"
            "返回型号、空闲数量、所属套装、分组、物主、已上传数据手册/原理图链接；"
            "可选传入 required_items 顺便核对哪些器件已有可复用、哪些缺少。"
            "优先读取远程 VPS（PARTBOX_REMOTE_URL），未配置远程凭证时自动读取本地库。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "可选：按硬件名称、型号、芯片、套装名或立创编号筛选；留空返回全部硬件",
                },
                "only_available": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否仅返回当前空闲可调用的硬件（设为 false 可同时查看被项目占用的硬件）",
                },
                "include_team": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否包含电赛小队队友共享的硬件",
                },
                "include_manuals": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否附带每个硬件关联的数据手册/规格书/引脚图列表与在线查看链接",
                },
                "required_items": {
                    "type": "array",
                    "description": "可选：写代码或设计方案时需要的器件名称列表，自动核对现有库存与缺料情况",
                    "items": {"type": "string"},
                },
                "site_url": {
                    "type": "string",
                    "description": "可选：VPS 网站地址（留空自动读取环境变量 PARTBOX_REMOTE_URL）",
                },
                "username": {
                    "type": "string",
                    "description": "可选：登录账号名（留空读取 PARTBOX_USERNAME）",
                },
                "password": {
                    "type": "string",
                    "description": "可选：登录密码（留空读取 PARTBOX_PASSWORD）",
                },
                "token": {
                    "type": "string",
                    "description": "可选：已登录 Bearer Token",
                },
            },
        },
    },
    {
        "name": "ingest_hardware_to_vps",
        "description": (
            "【写入硬件】根据本地硬件文档、资料夹/ZIP 压缩包、套装名称或整理好的器件列表，向 PartBox VPS 硬件库写入资料。"
            "采用两阶段「Agent 引导提问 -> 确认推送」流程："
            "① 先用 mode='prepare'（默认）只读扫描文档/手册/套装，整理出硬件清单、型号、接口、参考价与待上传手册，并返回 guided_questions 引导问题列表；"
            "Agent 应先向用户展示整理结果并围绕 guided_questions 引导提问确认（如套装归属、实付总价、自定义分组、是否共享、手册筛选等）；"
            "② 待用户确认或补充后，再调用 mode='push' 将最终内容连同 PDF/图片手册一键推送到 VPS。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["prepare", "push"],
                    "default": "prepare",
                    "description": "prepare=解析文档并生成整理清单与 Agent 引导提问（不写库）；push=将用户确认后的内容正式推送到 VPS",
                },
                "folder_path": {
                    "type": "string",
                    "description": "可选：本地硬件或开发板套装资料夹绝对路径（支持嵌套子目录与未解压 ZIP，只读不改原文件）",
                },
                "datasheet_path": {
                    "type": "string",
                    "description": "可选：单个本地数据手册/原理图/规格书路径（支持直接文件路径或 `zip路径::内部文件`）",
                },
                "kit_query": {
                    "type": "string",
                    "description": "可选：硬件套装名称或预设 ID（如 野火小智7天入门stm32高级版 / 江协科技stm32配套）",
                },
                "raw_text": {
                    "type": "string",
                    "description": "可选：粘贴的淘宝/立创订单文本、BOM 清单或自由文本，自动批量解析为硬件条目（已替代网页端批量入库）",
                },
                "items": {
                    "type": "array",
                    "description": "可选：整理并经用户确认后的硬件对象列表（可含 name, model, quantity, unit_price, price_source, kit_name, group_name, manuals）",
                    "items": {"type": "object"},
                },
                "kit_name": {
                    "type": "string",
                    "description": "可选：统一归属的套装名称（用于前端按套装折叠显示，散件留空）",
                },
                "group_name": {
                    "type": "string",
                    "description": "可选：统一指定的自定义分组名称（如 主控板 / 传感器 / 电机驱动）",
                },
                "paid_price": {
                    "type": "number",
                    "description": "可选：套装或订单实付总价（元），填写后自动按比例分摊各模块单价",
                },
                "shared": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否对电赛小队队友公开共享",
                },
                "merge_existing": {
                    "type": "boolean",
                    "default": True,
                    "description": "同名同型号硬件是否合并累加数量",
                },
                "upload_manuals": {
                    "type": "boolean",
                    "default": True,
                    "description": "推送时是否同步上传关联的 PDF/图片/MD 数据手册",
                },
                "manuals_only": {
                    "type": "boolean",
                    "default": False,
                    "description": "设为 true 时跳过入库累加数量，仅按 (套装名, 型号/名称) 定位已有硬件补传数据手册",
                },
                "note": {
                    "type": "string",
                    "description": "可选：本次入库备注",
                },
                "site_url": {
                    "type": "string",
                    "description": "可选：VPS 网站地址，如 http://127.0.0.1:8000（留空读取 PARTBOX_REMOTE_URL）",
                },
                "username": {
                    "type": "string",
                    "description": "可选：VPS 登录账号（留空读取 PARTBOX_USERNAME）",
                },
                "password": {
                    "type": "string",
                    "description": "可选：VPS 登录密码（留空读取 PARTBOX_PASSWORD）",
                },
                "token": {
                    "type": "string",
                    "description": "可选：已登录 Bearer Token",
                },
                "act_as_user_id": {
                    "type": "string",
                    "description": "可选：root 管理员推送到指定同队成员视角",
                },
            },
        },
    },
]


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-（）()]+", "", (s or "").lower())


def _match_required_items(pool: list[dict[str, Any]], required_items: list[str]) -> dict[str, Any]:
    available_now: list[dict[str, Any]] = []
    occupied: list[dict[str, Any]] = []
    missing: list[str] = []

    for raw in required_items:
        req_name = str(raw or "").strip()
        if not req_name:
            continue
        rn = _norm(req_name)
        tokens = [t for t in re.split(r"[\s_\-]+", req_name.lower()) if len(t) >= 2]
        best = None
        best_score = 0
        for p in pool:
            hay = f"{p.get('name', '')} {p.get('model', '')} {p.get('lcsc_code', '')} {p.get('kit_name', '')}".lower()
            hn = _norm(hay)
            score = 0
            if rn and rn in hn:
                score += 50
            for tok in tokens:
                if tok in hay:
                    score += 15
            if score > best_score:
                best_score = score
                best = p

        if best is not None and best_score >= 15:
            avail = int(best.get("available_qty") or 0)
            entry = {
                "required": req_name,
                "matched_name": best.get("name", ""),
                "model": best.get("model", ""),
                "kit_name": best.get("kit_name", ""),
                "owner": best.get("owner_name", ""),
                "available_qty": avail,
                "quantity": int(best.get("quantity") or 0),
                "active_projects": best.get("active_projects") or [],
            }
            if avail > 0:
                available_now.append(entry)
            else:
                occupied.append(entry)
        else:
            missing.append(req_name)

    return {
        "available_now": available_now,
        "occupied": occupied,
        "missing": missing,
    }


def _fetch_remote_inventory(
    site_url: str,
    username: str,
    password: str,
    token: str,
    *,
    query: str,
    only_available: bool,
    include_team: bool,
    include_manuals: bool,
) -> dict[str, Any]:
    base = site_url.rstrip("/")
    headers: dict[str, str] = {}
    logged_in_here = False
    with httpx.Client(base_url=base, timeout=20.0, trust_env=False) as client:
        if token:
            headers["Authorization"] = f"Bearer {token}"
        else:
            r_login = client.post("/api/auth/login", json={"username": username, "password": password})
            if r_login.status_code != 200:
                raise RuntimeError(f"远程 VPS 登录失败 ({r_login.status_code}): {r_login.text[:200]}")
            tok = r_login.json().get("token") or ""
            headers["Authorization"] = f"Bearer {tok}"
            logged_in_here = True

        try:
            params: dict[str, Any] = {
                "scope": "team" if include_team else "mine",
                "only_available": "true" if only_available else "false",
            }
            if query:
                params["q"] = query
            r_parts = client.get("/api/parts", params=params, headers=headers)
            if r_parts.status_code != 200:
                raise RuntimeError(f"读取远程硬件库失败 ({r_parts.status_code}): {r_parts.text[:200]}")
            raw_parts = r_parts.json() or []

            out_parts: list[dict[str, Any]] = []
            for p in raw_parts:
                manuals_info: list[dict[str, Any]] = []
                if include_manuals and int(p.get("manual_count") or 0) > 0:
                    r_man = client.get(f"/api/parts/{p['id']}/manuals", headers=headers)
                    if r_man.status_code == 200:
                        for m in r_man.json() or []:
                            manuals_info.append(
                                {
                                    "title": m.get("title") or m.get("filename") or "",
                                    "filename": m.get("filename") or "",
                                    "preview_url": f"{base}/api/manuals/{m['id']}/file",
                                    "download_url": f"{base}/api/manuals/{m['id']}/file?download=1",
                                }
                            )
                out_parts.append(
                    {
                        "id": p.get("id", ""),
                        "name": p.get("name", ""),
                        "model": p.get("model", ""),
                        "kit_name": p.get("kit_name", ""),
                        "group_name": p.get("group_name", ""),
                        "owner_name": p.get("owner_name", ""),
                        "available_qty": int(p.get("available_qty") or 0),
                        "quantity": int(p.get("quantity") or 0),
                        "active_projects": p.get("active_projects") or [],
                        "price_source": p.get("price_source", ""),
                        "unit_price": float(p.get("unit_price") or 0),
                        "lcsc_code": p.get("lcsc_code", ""),
                        "manuals": manuals_info,
                    }
                )
        finally:
            if logged_in_here:
                try:
                    client.post("/api/auth/logout", headers=headers)
                except Exception:
                    pass

    return {"source": "remote_vps", "site_url": base, "parts": out_parts}


def _fetch_local_inventory(
    *,
    user_id: str,
    query: str,
    only_available: bool,
    include_team: bool,
    include_manuals: bool,
) -> dict[str, Any]:
    scope = "team" if include_team else "mine"
    pool = fetch_hardware_pool(scope, user_id)
    q_low = query.lower()

    manual_map: dict[str, list[dict[str, Any]]] = {}
    if include_manuals and pool:
        with db_session() as conn:
            part_ids = [p["id"] for p in pool]
            placeholders = ",".join("?" for _ in part_ids)
            rows = conn.execute(
                f"SELECT id, part_id, title, filename FROM part_manuals WHERE part_id IN ({placeholders}) ORDER BY created_at DESC",
                part_ids,
            ).fetchall()
            for r in rows:
                manual_map.setdefault(r["part_id"], []).append(
                    {
                        "title": r["title"] or r["filename"],
                        "filename": r["filename"],
                        "preview_url": f"/api/manuals/{r['id']}/file",
                        "download_url": f"/api/manuals/{r['id']}/file?download=1",
                    }
                )

    out_parts: list[dict[str, Any]] = []
    for p in pool:
        if only_available and int(p.get("available_qty") or 0) <= 0:
            continue
        hay = (
            f"{p.get('name', '')} {p.get('model', '')} {p.get('lcsc_code', '')} "
            f"{p.get('kit_name', '')} {p.get('group_name', '')} {p.get('pinout_notes', '')}"
        ).lower()
        if q_low and q_low not in hay:
            continue
        out_parts.append(
            {
                "id": p.get("id", ""),
                "name": p.get("name", ""),
                "model": p.get("model", ""),
                "kit_name": p.get("kit_name", ""),
                "group_name": p.get("group_name", ""),
                "owner_name": p.get("owner_name", ""),
                "available_qty": int(p.get("available_qty") or 0),
                "quantity": int(p.get("quantity") or 0),
                "active_projects": p.get("active_projects") or [],
                "price_source": p.get("price_source", ""),
                "unit_price": float(p.get("unit_price") or 0),
                "lcsc_code": p.get("lcsc_code", ""),
                "manuals": manual_map.get(p["id"], []) if include_manuals else [],
            }
        )
    return {"source": "local_db", "site_url": "", "parts": out_parts}


def _handle_read_hardware_inventory(args: dict[str, Any], *, user_id: str) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    only_available = bool(args.get("only_available", True))
    include_team = bool(args.get("include_team", True))
    include_manuals = bool(args.get("include_manuals", True))
    required_items = [str(x).strip() for x in (args.get("required_items") or []) if str(x).strip()]

    site_url = str(args.get("site_url") or os.environ.get("PARTBOX_REMOTE_URL") or "").strip()
    username = str(args.get("username") or os.environ.get("PARTBOX_USERNAME") or "").strip()
    password = str(args.get("password") or os.environ.get("PARTBOX_PASSWORD") or "").strip()
    token = str(args.get("token") or os.environ.get("PARTBOX_TOKEN") or "").strip()

    use_remote = bool(site_url and (token or (username and password)))
    if use_remote:
        fetched = _fetch_remote_inventory(
            site_url,
            username,
            password,
            token,
            query=query,
            only_available=only_available,
            include_team=include_team,
            include_manuals=include_manuals,
        )
    else:
        fetched = _fetch_local_inventory(
            user_id=user_id,
            query=query,
            only_available=only_available,
            include_team=include_team,
            include_manuals=include_manuals,
        )

    parts = fetched["parts"]
    kits_summary: dict[str, int] = {}
    standalone_count = 0
    for p in parts:
        kn = (p.get("kit_name") or "").strip()
        if kn:
            kits_summary[kn] = kits_summary.get(kn, 0) + 1
        else:
            standalone_count += 1

    res: dict[str, Any] = {
        "source": fetched["source"],
        "site_url": fetched["site_url"],
        "account": {
            "username": username if use_remote else f"local:{user_id}",
            "site_url": fetched["site_url"] or "local_db",
        },
        "total_count": len(parts),
        "standalone_count": standalone_count,
        "kits_summary": kits_summary,
        "parts": parts,
    }
    if required_items:
        # 核对 BOM 时若只查了空闲件，也一并基于当前列表给出对照
        res["bom_check"] = _match_required_items(parts, required_items)
    return res


def _build_guided_questions(
    *,
    items: list[dict[str, Any]],
    detected_kit_name: str,
    paid_price: float | None,
    group_name: str,
    has_manuals: int,
    has_remote_creds: bool,
) -> list[dict[str, str]]:
    questions: list[dict[str, str]] = []
    questions.append(
        {
            "key": "kit_name",
            "question": (
                f"这批 {len(items)} 项硬件是否归入套装「{detected_kit_name}」（网页端将自动按套装折叠），还是作为散件入库？"
                if detected_kit_name
                else f"这批 {len(items)} 项硬件是否属于某个套装（填套装名可按套装折叠），还是作为独立散件入库？"
            ),
            "default_suggestion": detected_kit_name or "散件（留空）",
        }
    )
    est_sum = round(sum(float(it.get("unit_price") or 0) * int(it.get("quantity") or 1) for it in items), 2)
    questions.append(
        {
            "key": "paid_price",
            "question": (
                f"当前估算总价为 ¥{est_sum:.2f}"
                + (f"（已按实付 ¥{paid_price:.2f} 分摊）" if paid_price is not None else "，你实际购买花了多少钱？（提供实付总价后我可按比例分摊单价）")
            ),
            "default_suggestion": f"¥{paid_price:.2f}" if paid_price is not None else f"沿用估算价 ¥{est_sum:.2f}",
        }
    )
    questions.append(
        {
            "key": "group_and_share",
            "question": (
                f"是否需要统一归类到某个自定义分组（当前：{group_name or '按模块自动分组'}），以及是否向电赛小队队友公开共享？"
            ),
            "default_suggestion": f"分组={group_name or '自动分组'}，默认向小队共享",
        }
    )
    if has_manuals > 0:
        questions.append(
            {
                "key": "upload_manuals",
                "question": f"共识别到 {has_manuals} 份关联数据手册/原理图/规格书，是否随硬件一并上传到 VPS？（上传后队友和写代码的 Agent 可直接查引脚）",
                "default_suggestion": "全部随硬件上传（upload_manuals=true）",
            }
        )
    if not has_remote_creds:
        questions.append(
            {
                "key": "vps_credentials",
                "question": "当前环境未检测到 PARTBOX_USERNAME / PARTBOX_PASSWORD，推送到 VPS（默认 http://127.0.0.1:8000）时请确认要推送的账号名与密码。",
                "default_suggestion": f"目标地址 {DEFAULT_REMOTE_URL}",
            }
        )
    return questions


def _prepare_items_from_args(args: dict[str, Any]) -> tuple[list[dict[str, Any]], str, str, dict[str, Any]]:
    """根据 folder_path / datasheet_path / kit_query / items 统一整理硬件条目。"""
    paid_price = args.get("paid_price")
    override_kit = str(args.get("kit_name") or "").strip()
    override_group = str(args.get("group_name") or "").strip()
    extra_meta: dict[str, Any] = {}

    items: list[dict[str, Any]] = [dict(it) for it in (args.get("items") or []) if isinstance(it, dict)]
    detected_kit_name = override_kit
    default_note = str(args.get("note") or "").strip()

    if not items and args.get("folder_path"):
        scanned = scan_hardware_folder(
            folder_path=str(args["folder_path"]),
            inspect_zips=True,
            extract_pdf_text=True,
            paid_price=paid_price,
        )
        items = scanned["items"]
        detected_kit_name = override_kit or scanned.get("kit_name", "")
        default_note = default_note or f"MCP 文档整理推送：{detected_kit_name}"
        extra_meta = {
            "source_type": "folder",
            "folder_path": scanned.get("folder_path", ""),
            "vendor": scanned.get("vendor", ""),
            "estimated_total_price": scanned.get("estimated_total_price", 0.0),
        }
    elif not items and args.get("datasheet_path"):
        parsed = parse_datasheet_file(file_path=str(args["datasheet_path"]), max_chars=3500)
        chip = parsed["chip_codes"][0] if parsed.get("chip_codes") else ""
        fname = parsed.get("filename") or Path(str(args["datasheet_path"])).name
        stem = Path(fname).stem
        price_hit = parsed.get("price_match") or {}
        ifaces = " / ".join(parsed.get("interfaces") or [])
        volt = parsed.get("voltage") or ""
        pin_hint = " · ".join([x for x in [f"接口: {ifaces}" if ifaces else "", f"供电: {volt}" if volt else ""] if x])
        items = [
            {
                "name": price_hit.get("name") or stem,
                "model": chip or price_hit.get("model") or stem,
                "quantity": 1,
                "unit_price": float(price_hit.get("unit_price") or (paid_price or 0.0)),
                "price_source": price_hit.get("vendor") or parsed.get("vendor") or "",
                "lcsc_code": price_hit.get("lcsc_code") or "",
                "kit_name": detected_kit_name,
                "group_name": override_group or price_hit.get("suggested_group") or "其他",
                "pinout_notes": pin_hint,
                "manuals": [
                    {
                        "title": stem,
                        "filename": fname,
                        "source_ref": str(args["datasheet_path"]),
                    }
                ],
            }
        ]
        default_note = default_note or f"MCP 单手册解析入库：{stem}"
        extra_meta = {
            "source_type": "datasheet",
            "parsed_datasheet": {
                "filename": fname,
                "vendor": parsed.get("vendor", ""),
                "chip_codes": parsed.get("chip_codes", []),
                "interfaces": parsed.get("interfaces", []),
                "voltage": volt,
            },
        }
    elif not items and args.get("kit_query"):
        q = str(args["kit_query"]).strip()
        is_kit_id = q.startswith("kit_")
        kit_res = asyncio.run(
            resolve_kit_async(
                kit_id=q if is_kit_id else None,
                query="" if is_kit_id else q,
                paid_price=paid_price,
                use_ai=False,
            )
        )
        items = kit_res["items"]
        detected_kit_name = override_kit or kit_res.get("kit_name", "")
        default_note = default_note or f"MCP 套装推送：{detected_kit_name}"
        extra_meta = {
            "source_type": "kit",
            "kit_id": kit_res.get("kit_id", ""),
            "vendor": kit_res.get("vendor", ""),
            "kit_price": kit_res.get("kit_price", 0.0),
        }
    elif not items and args.get("raw_text"):
        parsed_rows = parse_order_text(str(args["raw_text"]))
        items = [
            {
                "name": str(it.get("name") or ""),
                "model": str(it.get("model") or ""),
                "quantity": int(it.get("quantity") or 1),
                "unit_price": float(it.get("unit_price") or 0.0),
                "price_source": str(it.get("price_source") or ""),
                "lcsc_code": str(it.get("lcsc_code") or ""),
                "kit_name": detected_kit_name or str(it.get("kit_name") or ""),
                "group_name": override_group or str(it.get("group_name") or ""),
                "pinout_notes": str(it.get("pinout_notes") or ""),
            }
            for it in parsed_rows
        ]
        default_note = default_note or "MCP 批量清单解析推送"
        extra_meta = {"source_type": "raw_text"}

    # 应用用户/Agent 显式覆盖的 kit_name / group_name
    for it in items:
        if override_kit:
            it["kit_name"] = override_kit
        elif detected_kit_name and not (it.get("kit_name") or "").strip():
            it["kit_name"] = detected_kit_name
        if override_group:
            it["group_name"] = override_group

    default_note = default_note or (f"MCP 整理推送：{detected_kit_name}" if detected_kit_name else "MCP 整理推送")
    return items, detected_kit_name, default_note, extra_meta


def _handle_ingest_hardware_to_vps(args: dict[str, Any]) -> dict[str, Any]:
    mode = str(args.get("mode") or "prepare").strip().lower()
    if mode not in ("prepare", "push"):
        raise ValueError("mode 仅支持 'prepare' 或 'push'")

    items, detected_kit_name, note, extra_meta = _prepare_items_from_args(args)
    if not items:
        raise ValueError("请至少提供 folder_path、datasheet_path、kit_query、raw_text 或 items 之一")

    manual_count = sum(len(it.get("manuals") or []) for it in items)
    site_url = str(args.get("site_url") or os.environ.get("PARTBOX_REMOTE_URL") or DEFAULT_REMOTE_URL).strip()
    username = str(args.get("username") or os.environ.get("PARTBOX_USERNAME") or "").strip()
    password = str(args.get("password") or os.environ.get("PARTBOX_PASSWORD") or "").strip()
    token = str(args.get("token") or os.environ.get("PARTBOX_TOKEN") or "").strip()

    if mode == "prepare":
        est_total = round(sum(float(it.get("unit_price") or 0) * int(it.get("quantity") or 1) for it in items), 2)
        guided = _build_guided_questions(
            items=items,
            detected_kit_name=detected_kit_name,
            paid_price=args.get("paid_price"),
            group_name=str(args.get("group_name") or "").strip(),
            has_manuals=manual_count,
            has_remote_creds=bool(token or (username and password)),
        )
        return {
            "status": "awaiting_user_confirmation",
            "mode": "prepare",
            "agent_instruction": (
                "请先向用户展示下方 parsed_summary 的整理结果，并围绕 guided_questions 引导用户确认或补充信息；"
                "待用户明确确认后，再使用 mode='push' 并带上最终确认的 items 与参数推送到 VPS。"
            ),
            "parsed_summary": {
                "item_count": len(items),
                "manual_count": manual_count,
                "kit_name": detected_kit_name,
                "estimated_total_price": est_total,
                "target_vps_url": site_url,
                **extra_meta,
            },
            "guided_questions": guided,
            "items": items,
        }

    # mode == "push"
    pushed = push_hardware_to_partbox(
        items=items,
        site_url=site_url,
        username=username,
        password=password,
        token=token,
        act_as_user_id=str(args.get("act_as_user_id") or ""),
        note=note,
        merge_existing=bool(args.get("merge_existing", True)),
        shared=bool(args.get("shared", True)),
        upload_manuals=bool(args.get("upload_manuals", True)),
        manuals_only=bool(args.get("manuals_only", False)),
    )
    return {
        "status": "pushed_to_vps",
        "mode": "push",
        "kit_name": detected_kit_name,
        **pushed,
    }


def handle_tool_call(name: str, args: dict[str, Any] | None = None, *, user_id: str = "usr_me") -> dict[str, Any]:
    init_db()
    args = args or {}

    if name == "read_hardware_inventory":
        return _handle_read_hardware_inventory(args, user_id=user_id)

    if name == "ingest_hardware_to_vps":
        return _handle_ingest_hardware_to_vps(args)

    raise ValueError(f"未知 MCP 工具: {name}（当前仅开放 read_hardware_inventory 与 ingest_hardware_to_vps）")


def get_inventory_summary_resource() -> str:
    init_db()
    pool = fetch_hardware_pool("team", "usr_me")
    return json.dumps({"total_skus": len(pool), "parts": pool}, ensure_ascii=False, indent=2)
