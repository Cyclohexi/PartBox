"""AI 结合硬件全量信息与本地硬件手册（PDF / Markdown / TXT / 图片）的智能查价引擎。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.ai_advisor import _call_online_llm, _record_ai_log, load_user_ai_config
from backend.database import can_view_part, db_session, get_manuals_dir
from backend.lcsc import build_vendor_links, lookup_lcsc_price

MAX_EXCERPT_PER_FILE = 1800
MAX_TOTAL_EXCERPT = 4500

BRAND_CLUES = (
    "天猛星", "地猛星", "实战派", "立创开发板", "立创", "LCKFB",
    "正点原子", "ALIENTEK", "M48Z",
    "野火电子", "野火小智", "野火", "EmbedFire",
    "江协科技", "江科大", "科协电子",
    "指南者", "霸道", "霸天虎", "挑战者", "小智", "骄阳",
    "探索者", "战舰", "精英", "阿波罗", "鲁班猫", "LubanCat",
    "CanMV", "OpenMV",
)

CHIP_CODE_RE = re.compile(
    r"\b(?:C\d{4,9}|MSPM0G\d+|STM32[A-Z0-9]+|ESP32[A-Z0-9\-]*|RK35\d+|TB6612[A-Z0-9]*|MPU-?6050|RP2040|LM2596[A-Z\-]*|AMS1117[0-9.\-]*|CH340[A-Z]?|K230|OpenMV\d*)\b",
    re.IGNORECASE,
)

PRICE_LOOKUP_SYSTEM_PROMPT = """你是一位精通中国嵌入式硬件采购（立创商城、立创开发板、正点原子 ALIENTEK、野火电子 EmbedFire、CanMV/OpenMV 及淘宝主流电子模块）的硬件资产评估专家。
现在给你一个硬件的已有字段信息、已上传硬件手册（文件名/标题/正文摘录）以及本地多品牌参考库候选结果。请你综合所有线索完成品牌识别、价格估算与来源分类。

请严格按以下原则判断并返回纯 JSON（不要输出 Markdown 围栏以外的任何多余文字）：
1. 必须优先结合手册标题、文件名与 PDF/文档正文摘录识别真实厂商与型号（例如手册写了“天猛星 / LCKFB-TMX”，就是立创开发板 ¥49.90 而不是裸芯片 ¥10.51；写了“野火小智 / 野火指南者 / EmbedFire”，就是野火电子；写了“正点原子 / ALIENTEK / 精英 / 战舰”，就是正点原子）。对于野火电子、正点原子等非立创品牌开发板/核心板，不要套用立创裸芯片编号（如 C8734），`lcsc_code` 请留空字符串 `""`。
2. price_source 必须明确分类，优先从以下标准分类中选一个最准确的：
   - "立创开发板"（如天猛星/地猛星/实战派等 LCKFB 板卡）
   - "立创商城"（如芯片/元器件/C编号器件）
   - "正点原子"（如 Mini/精英/战舰/探索者/阿波罗/DNESP32S3/M48Z-M3/ATK-DAP 等）
   - "野火电子"（如小智/指南者/霸道/霸天虎/挑战者/骄阳/鲁班猫/野火 DAP 等）
   - "嘉楠 CanMV" / "星瞳 OpenMV" / "开源/通用模块" / "其他品牌"
3. 若 catalog_candidates 中已包含准确对应型号，请以该国内人民币参考价为基础给出 unit_price；若不在目录中，请结合常见国内电商价格合理估算 unit_price（人民币浮点数）。
4. 输出 JSON 结构固定为：
{
  "identified_brand": "立创开发板 / 立创商城 / 正点原子 / 野火电子 / 其他",
  "identified_product": "完整商品名称",
  "identified_model": "准确型号或料号",
  "lcsc_code": "仅立创商城/立创开发板填Cxxxx，野火/正点原子等板卡请留空字符串",
  "unit_price": 49.9,
  "price_range": "¥45 ~ ¥55",
  "price_source": "立创开发板",
  "confidence": "high / medium / low",
  "reasoning": "用1-2句简明说明是如何结合硬件名称/型号/已上传手册判断出品牌和价格的"
}"""


def _read_pdf_excerpt(path: Path) -> str:
    text_chunks: list[str] = []
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        for page in reader.pages[:3]:
            t = page.extract_text() or ""
            if t.strip():
                text_chunks.append(t)
    except Exception:
        text_chunks = []

    if not text_chunks:
        try:
            import fitz  # PyMuPDF

            doc = fitz.open(str(path))
            for idx in range(min(3, len(doc))):
                t = doc[idx].get_text() or ""
                if t.strip():
                    text_chunks.append(t)
            doc.close()
        except Exception:
            pass

    merged = re.sub(r"\s+", " ", " ".join(text_chunks)).strip()
    return merged[:MAX_EXCERPT_PER_FILE]


def _read_image_meta(path: Path) -> str:
    try:
        from PIL import Image

        with Image.open(path) as img:
            return f"[图片 {img.width}x{img.height}px]"
    except Exception:
        return "[图片手册]"


def extract_manuals_context(part_id: str | None) -> list[dict[str, Any]]:
    """读取硬件名下所有已上传本地手册的元数据与文本/图片摘要。"""
    if not part_id:
        return []
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT id, title, filename, stored_name, content_type, file_size
            FROM part_manuals
            WHERE part_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT 8
            """,
            (part_id,),
        ).fetchall()

    manuals_dir = get_manuals_dir()
    out: list[dict[str, Any]] = []
    total_chars = 0

    for r in rows:
        path = manuals_dir / r["stored_name"]
        ext = Path(r["filename"]).suffix.lower()
        excerpt = ""
        if path.is_file() and total_chars < MAX_TOTAL_EXCERPT:
            budget = MAX_TOTAL_EXCERPT - total_chars
            if ext == ".pdf":
                excerpt = _read_pdf_excerpt(path)[:budget]
            elif ext in (".md", ".txt"):
                try:
                    raw = path.read_text(encoding="utf-8", errors="replace")
                    excerpt = re.sub(r"\s+", " ", raw).strip()[: min(MAX_EXCERPT_PER_FILE, budget)]
                except Exception:
                    excerpt = ""
            elif ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                excerpt = _read_image_meta(path)
            total_chars += len(excerpt)

        out.append(
            {
                "id": r["id"],
                "title": r["title"],
                "filename": r["filename"],
                "file_size": int(r["file_size"]),
                "excerpt": excerpt,
            }
        )
    return out


def _extract_manual_clues(manuals: list[dict[str, Any]], extra_manual_names: list[str] | None = None) -> list[str]:
    """从已上传手册的标题、文件名及正文摘录中抽取品牌与型号线索。"""
    chunks = [*(extra_manual_names or [])]
    for m in manuals:
        chunks.extend([m.get("title", ""), m.get("filename", ""), m.get("excerpt", "")])
    blob = " ".join(c for c in chunks if c)
    if not blob.strip():
        return []

    clues: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        key = tok.lower()
        if key not in seen:
            seen.add(key)
            clues.append(tok)

    blob_low = blob.lower()
    for marker in BRAND_CLUES:
        if marker.lower() in blob_low:
            _add(marker)

    for hit in CHIP_CODE_RE.findall(blob):
        _add(hit.upper() if hit.lower().startswith("c") and hit[1:].isdigit() else hit)

    return clues[:10]


def _detect_explicit_brand(text: str) -> str:
    low = (text or "").lower()
    if any(k in low for k in ("野火", "embedfire", "ebf-", "小智", "骄阳", "指南者", "霸道", "霸天虎", "挑战者", "鲁班猫", "lubancat")):
        return "野火电子"
    if any(k in low for k in ("江协", "江科大", "科协电子")):
        return "江协科技"
    if any(k in low for k in ("正点原子", "正点", "alientek", "atk-", "m48z", "战舰", "探索者", "阿波罗")):
        return "正点原子"
    if any(k in low for k in ("立创开发板", "lckfb", "天猛星", "地猛星", "实战派")):
        return "立创开发板"
    if "canmv" in low or "嘉楠" in low:
        return "嘉楠 CanMV"
    if "openmv" in low or "星瞳" in low:
        return "星瞳 OpenMV"
    return ""


def _normalize_price_source(raw: str, lcsc_code: str = "") -> str:
    s = (raw or "").strip()
    low = s.lower()
    if any(k in low for k in ("立创开发板", "lckfb", "天猛星", "地猛星", "实战派")):
        return "立创开发板"
    if any(k in low for k in ("立创", "lcsc", "szlcsc")) or (not s and lcsc_code):
        return "立创商城"
    if any(k in low for k in ("正点原子", "alientek", "atk")):
        return "正点原子"
    if any(k in low for k in ("野火", "embedfire", "ebf")):
        return "野火电子"
    if any(k in low for k in ("江协", "江科大", "科协")):
        return "江协科技"
    if "canmv" in low or "嘉楠" in low:
        return "嘉楠 CanMV"
    if "openmv" in low or "星瞳" in low:
        return "星瞳 OpenMV"
    return s or "开源/通用模块"


def _gather_candidates(queries: list[str]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    for q in queries:
        q_clean = (q or "").strip()
        if not q_clean:
            continue
        res = lookup_lcsc_price(q_clean, try_online=False)
        for m in res["matches"]:
            key = (m.get("lcsc_code", ""), m.get("model", ""), m.get("name", ""))
            if key not in seen_keys:
                seen_keys.add(key)
                merged.append(m)
    return merged[:8]


async def ai_lookup_hardware_price(
    part_id: str | None = None,
    name: str = "",
    model: str = "",
    lcsc_code: str = "",
    group_name: str = "",
    extra_manual_names: list[str] | None = None,
    use_ai: bool = True,
    user_id: str = "usr_me",
) -> dict[str, Any]:
    """综合硬件全部字段与已上传手册内容，调用在线大模型或本地多品牌引擎智能识别价格与来源分类。"""
    db_part: dict[str, Any] = {}
    if part_id:
        with db_session() as conn:
            row = conn.execute(
                """
                SELECT p.*, g.name AS group_name
                FROM parts p
                LEFT JOIN groups g ON g.id = p.group_id
                WHERE p.id = ?
                """,
                (part_id,),
            ).fetchone()
            if row is not None:
                if not can_view_part(conn, user_id, row):
                    raise HTTPException(status_code=403, detail="无权查询该硬件的价格或手册")
                db_part = dict(row)

    eff_name = name.strip() or db_part.get("name", "")
    eff_model = model.strip() or db_part.get("model", "")
    eff_lcsc = lcsc_code.strip().upper() or db_part.get("lcsc_code", "")
    eff_group = group_name.strip() or db_part.get("group_name", "")
    extra_names = [x.strip() for x in (extra_manual_names or []) if x and x.strip()]

    manuals = extract_manuals_context(part_id)
    clues = _extract_manual_clues(manuals, extra_names)
    explicit_brand = _detect_explicit_brand(" ".join([eff_name, eff_model, *clues]))
    non_lcsc_brand = explicit_brand in ("野火电子", "江协科技", "正点原子", "嘉楠 CanMV", "星瞳 OpenMV")

    clue_query = " ".join(clues[:6])
    direct_parts = (eff_name, eff_model) if non_lcsc_brand else (eff_lcsc, eff_name, eff_model)
    direct_query = " ".join(dict.fromkeys(x for x in direct_parts if x))
    combined_query = " ".join(dict.fromkeys(x for x in (eff_name, eff_model, *clues[:4]) if x))

    # 当存在手册品牌/型号线索时优先用线索检索，再补充直接字段检索结果
    candidates = _gather_candidates([clue_query, combined_query, direct_query] if clues else [direct_query])
    if explicit_brand:
        candidates.sort(key=lambda c: 0 if c.get("vendor") == explicit_brand else 1)

    link_query = " ".join(dict.fromkeys(x for x in (eff_name, eff_model) if x)) or clue_query or direct_query
    if not non_lcsc_brand and not link_query:
        link_query = eff_lcsc
    vendor_links = build_vendor_links(link_query, preferred_vendor=explicit_brand)

    settings = load_user_ai_config(user_id)
    ai_mode = settings.get("ai_mode", "auto")
    api_key = (settings.get("api_key") or "").strip()
    fallback_reason = ""

    if use_ai and ai_mode != "offline" and api_key:
        llm_payload = {
            "hardware": {
                "name": eff_name,
                "model": eff_model,
                "lcsc_code": eff_lcsc,
                "group_name": eff_group,
                "current_price": db_part.get("unit_price"),
                "current_price_source": db_part.get("price_source", ""),
            },
            "uploaded_manuals": [
                {
                    "title": m["title"],
                    "filename": m["filename"],
                    "text_excerpt": m["excerpt"],
                }
                for m in manuals
            ],
            "pending_manual_filenames": extra_names,
            "extracted_clues": clues,
            "catalog_candidates": [
                {
                    "vendor": c.get("vendor"),
                    "name": c.get("name"),
                    "model": c.get("model"),
                    "lcsc_code": c.get("lcsc_code"),
                    "unit_price": c.get("unit_price"),
                }
                for c in candidates
            ],
        }
        try:
            parsed, pt, ct = await _call_online_llm(PRICE_LOOKUP_SYSTEM_PROMPT, llm_payload, settings)
            raw_code = str(parsed.get("lcsc_code") or "").strip().upper()
            raw_source = str(parsed.get("price_source") or parsed.get("identified_brand") or "")
            price_source = _normalize_price_source(raw_source, raw_code)
            if price_source in ("野火电子", "正点原子"):
                raw_code = ""
            try:
                est_price = round(max(0.0, float(parsed.get("unit_price") or 0.0)), 2)
            except (TypeError, ValueError):
                est_price = float(candidates[0]["unit_price"]) if candidates else 0.0

            model_name = settings.get("model") or "deepseek-chat"
            _record_ai_log("price_lookup", "openai-compatible", model_name, "single-part", eff_name or link_query, pt, ct, owner_id=user_id)
            return {
                "provider": "openai-compatible",
                "model": model_name,
                "identified_brand": str(parsed.get("identified_brand") or price_source),
                "identified_product": str(parsed.get("identified_product") or eff_name or eff_model),
                "identified_model": str(parsed.get("identified_model") or eff_model),
                "lcsc_code": raw_code,
                "unit_price": est_price,
                "price_range": str(parsed.get("price_range") or (f"¥{est_price:.2f}" if est_price > 0 else "")),
                "price_source": price_source,
                "confidence": str(parsed.get("confidence") or "high"),
                "reasoning": str(parsed.get("reasoning") or "已由在线大模型结合硬件属性与手册内容完成品牌识别与价格评估。"),
                "used_manuals": [{"id": m["id"], "title": m["title"], "filename": m["filename"], "has_text": bool(m["excerpt"])} for m in manuals],
                "extra_manual_names": extra_names,
                "matches": candidates,
                "vendor_links": vendor_links,
                "fallback_reason": "",
            }
        except Exception as exc:
            fallback_reason = f"在线模型调用失败，已自动降级为本地多品牌+手册匹配（{exc.__class__.__name__}）"

    # 本地智能降级 / 离线模式（完整结合已上传手册正文与文件名线索）
    best = None
    if candidates:
        if non_lcsc_brand:
            best = next((c for c in candidates if c.get("vendor") == explicit_brand), None)
        else:
            best = candidates[0]

    if best is not None:
        vendor = best.get("vendor") or _normalize_price_source("", best.get("lcsc_code", ""))
        est_price = round(float(best["unit_price"]), 2)
        manual_note = (
            f"已读取 {len(manuals)} 份已上传手册（提取线索：{' / '.join(clues[:4])}），"
            if manuals and clues
            else (f"已检索 {len(manuals)} 份手册标题与硬件字段，" if manuals else "已结合硬件名称、型号与多品牌目录，")
        )
        return {
            "provider": "offline-manual-price-engine",
            "model": "partbox-price-v2",
            "identified_brand": vendor,
            "identified_product": best["name"],
            "identified_model": best["model"],
            "lcsc_code": "" if vendor in ("野火电子", "正点原子") else best.get("lcsc_code", ""),
            "unit_price": est_price,
            "price_range": f"¥{max(0.01, round(est_price * 0.9, 2)):.2f} ~ ¥{round(est_price * 1.15, 2):.2f}",
            "price_source": vendor,
            "confidence": "high" if (clues or best.get("lcsc_code")) else "medium",
            "reasoning": f"{manual_note}匹配到「{vendor}」参考条目：{best['name']}（¥{est_price:.2f}）。",
            "used_manuals": [{"id": m["id"], "title": m["title"], "filename": m["filename"], "has_text": bool(m["excerpt"])} for m in manuals],
            "extra_manual_names": extra_names,
            "matches": candidates,
            "vendor_links": vendor_links,
            "fallback_reason": fallback_reason,
        }

    # 未命中内置目录时，至少识别品牌来源
    inferred_brand = explicit_brand or _normalize_price_source(" ".join([eff_name, eff_model, *clues]), eff_lcsc)
    return {
        "provider": "offline-manual-price-engine",
        "model": "partbox-price-v2",
        "identified_brand": inferred_brand,
        "identified_product": eff_name or eff_model or "未命名硬件",
        "identified_model": eff_model,
        "lcsc_code": "" if non_lcsc_brand else eff_lcsc,
        "unit_price": round(float(db_part.get("unit_price") or 0.0), 2),
        "price_range": "",
        "price_source": inferred_brand,
        "confidence": "low",
        "reasoning": "内置主流品牌库暂未直接收录该细分型号；若需自动联网估价，请在「⚙ AI 设置」配置在线大模型 API Key，或点击下方立创/正点原子/野火直达链接比价。",
        "used_manuals": [{"id": m["id"], "title": m["title"], "filename": m["filename"], "has_text": bool(m["excerpt"])} for m in manuals],
        "extra_manual_names": extra_names,
        "matches": candidates,
        "vendor_links": vendor_links,
        "fallback_reason": fallback_reason,
    }
