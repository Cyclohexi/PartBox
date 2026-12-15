"""本地硬件资料夹扫描、数据手册（含 ZIP 压缩包内 PDF/文本/图片）解析与远程网站一键推送引擎。"""

from __future__ import annotations

import io
import logging
import mimetypes
import os
import re
import zipfile
from pathlib import Path
from typing import Any

import httpx

from backend.kits import KIT_CATALOG, _scale_items_to_paid_price
from backend.lcsc import lookup_lcsc_price
from backend.price_ai import _detect_explicit_brand

DOC_EXTENSIONS = {".pdf", ".md", ".txt", ".png", ".jpg", ".jpeg", ".webp", ".gif"}

NOISY_DOC_WORDS = (
    "工具链接", "软件链接", "下载前必读", "更新日志", "mdk-keil", "keil", "串口助手",
    "例程说明", "接线说明", "readme", "license", "changelog",
)
PRIORITY_DOC_WORDS = (
    "规格书", "规格手册", "数据手册", "datasheet", "原理图", "引脚", "尺寸图", "manual", "spec",
)
SKIP_FOLDER_PREFIXES = (
    "2-配套程序", "3-参考资料", "4-软件工具", "6-课件", "封装库", "allegro", "pcb", "例程",
)

EXT_CHIP_CODE_RE = re.compile(
    r"\b(?:"
    r"C\d{4,9}|MSPM0G\d+|STM32[A-Z0-9]+|ESP32[A-Z0-9\-]*|ESP8266[A-Z0-9\-]*|RK35\d+|"
    r"TB6612[A-Z0-9]*|MPU-?6050|RP2040|LM2596[A-Z\-]*|AMS1117[0-9.\-]*|CH340[A-Z]?|"
    r"VL53L0X|BMP280|MAX30102|W25Q\d+|WS281[23][A-Z]?|MQ\d+|DHT11|DHT22|HC-SR04|"
    r"SG90|TJA1050|SIT1051|MAX485|SP3485|EC11|SSD1306|K230|OpenMV\d*"
    r")\b",
    re.IGNORECASE,
)
VOLTAGE_RE = re.compile(r"\b(?:1\.8V|3\.3V|5V|12V|24V|3\.3V~5V|3\.3V/5V)\b", re.IGNORECASE)
INTERFACE_RE = re.compile(r"\b(?:I2C|IIC|SPI|UART|USART|PWM|ADC|DAC|CAN|RS485|SWD|JTAG|USB|GPIO)\b", re.IGNORECASE)


def _norm_key(text: str) -> str:
    return re.sub(r"[\s_\-（）()\[\]【】·,，/]+", "", (text or "").lower())


def _clean_module_title(raw_name: str) -> str:
    s = re.sub(r"^\d+[-_.\s]+", "", (raw_name or "").strip())
    s = s.replace("_", " ").strip()
    return s or raw_name.strip()


def _decode_zip_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw_bytes = info.filename.encode("cp437")
    except UnicodeEncodeError:
        # zipfile 已通过 Unicode Extra Field 解码为合法非 CP437 字符（如中文）
        return info.filename
    for enc in ("gbk", "gb18030", "utf-8"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return info.filename


def _natural_sort_key(name: str) -> tuple[Any, ...]:
    parts = re.split(r"(\d+)", name.lower())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p)


def _extract_pdf_bytes_text(data: bytes, max_pages: int = 4, max_chars: int = 3500) -> str:
    chunks: list[str] = []
    try:
        from pypdf import PdfReader

        logging.getLogger("pypdf").setLevel(logging.ERROR)
        reader = PdfReader(io.BytesIO(data), strict=False)
        for page in reader.pages[:max_pages]:
            txt = page.extract_text() or ""
            if txt.strip():
                chunks.append(txt)
    except Exception:
        chunks = []

    if not chunks:
        try:
            import fitz  # PyMuPDF

            doc = fitz.open(stream=data, filetype="pdf")
            for idx in range(min(max_pages, len(doc))):
                txt = doc[idx].get_text() or ""
                if txt.strip():
                    chunks.append(txt)
            doc.close()
        except Exception:
            pass

    merged = re.sub(r"\s+", " ", " ".join(chunks)).strip()
    return merged[:max_chars]


def _extract_image_meta(data: bytes) -> str:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            return f"[图片 {img.width}x{img.height}px]"
    except Exception:
        return "[图片手册]"


def _read_source_bytes(source_ref: str) -> tuple[str, bytes]:
    """读取本地路径或 `zip_path::member` 格式的文件字节与原始文件名。"""
    if "::" in source_ref:
        zip_path_str, member_name = source_ref.split("::", 1)
        zip_path = Path(zip_path_str)
        if not zip_path.is_file():
            raise FileNotFoundError(f"ZIP 文件不存在: {zip_path}")
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if _decode_zip_name(info) == member_name or info.filename == member_name:
                    return Path(member_name).name, zf.read(info)
        raise FileNotFoundError(f"ZIP 中未找到文件: {member_name} ({zip_path})")

    p = Path(source_ref)
    if not p.is_file():
        raise FileNotFoundError(f"手册文件不存在: {source_ref}")
    return p.name, p.read_bytes()


def parse_datasheet_file(file_path: str, max_chars: int = 3500) -> dict[str, Any]:
    """解析单个数据手册（支持直接路径或 `mod.zip::inner.pdf`），提取芯片型号、接口、供电、品牌与价格参考。"""
    filename, data = _read_source_bytes(file_path)
    ext = Path(filename).suffix.lower()

    excerpt = ""
    if ext == ".pdf":
        excerpt = _extract_pdf_bytes_text(data, max_pages=4, max_chars=max_chars)
    elif ext in (".md", ".txt"):
        for enc in ("utf-8", "gbk", "gb18030"):
            try:
                excerpt = re.sub(r"\s+", " ", data.decode(enc)).strip()[:max_chars]
                break
            except UnicodeDecodeError:
                continue
        if not excerpt:
            excerpt = re.sub(r"\s+", " ", data.decode("utf-8", errors="replace")).strip()[:max_chars]
    elif ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        excerpt = _extract_image_meta(data)

    blob = f"{filename} {excerpt}"
    chips = list(dict.fromkeys(EXT_CHIP_CODE_RE.findall(blob)))[:12]
    voltages = list(dict.fromkeys(v.upper() for v in VOLTAGE_RE.findall(blob)))[:6]
    interfaces = list(dict.fromkeys("I2C" if i.upper() == "IIC" else i.upper() for i in INTERFACE_RE.findall(blob)))[:10]
    brand = _detect_explicit_brand(blob)

    lookup_q = " ".join([brand, Path(filename).stem, *chips[:3]]).strip()
    price_res = lookup_lcsc_price(lookup_q, try_online=False)
    top_match = price_res["matches"][0] if price_res["matches"] else None

    return {
        "source_ref": file_path,
        "filename": filename,
        "size_bytes": len(data),
        "extension": ext,
        "identified_brand": brand or (top_match["vendor"] if top_match else ""),
        "chip_codes": chips,
        "voltages": voltages,
        "interfaces": interfaces,
        "excerpt": excerpt,
        "suggested_price": top_match["unit_price"] if top_match else 0.0,
        "suggested_vendor": top_match["vendor"] if top_match else (brand or ""),
        "suggested_model": chips[0] if chips else (top_match["model"] if top_match else ""),
        "catalog_matches": price_res["matches"][:3],
    }


def _manual_priority(filename: str) -> tuple[int, int, str]:
    low = filename.lower()
    ext = Path(filename).suffix.lower()
    if any(w in low for w in NOISY_DOC_WORDS):
        return (99, 99, low)
    if "__macosx" in low:
        return (99, 99, low)
    prio = 5
    for idx, kw in enumerate(PRIORITY_DOC_WORDS):
        if kw in low:
            prio = idx
            break
    if ext == ".txt" and prio == 5:
        return (98, 99, low)
    ext_rank = {".pdf": 0, ".md": 1, ".png": 2, ".jpg": 3, ".jpeg": 3, ".webp": 4, ".txt": 5}.get(ext, 8)
    return (prio, ext_rank, low)


def _collect_dir_manuals(dir_path: Path) -> list[dict[str, Any]]:
    candidates: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    for f in dir_path.rglob("*"):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        if ext not in DOC_EXTENSIONS:
            continue
        rank = _manual_priority(f.name)
        if rank[0] >= 98:
            continue
        candidates.append(
            (
                rank,
                {
                    "title": f.stem,
                    "filename": f.name,
                    "source_ref": str(f),
                    "size_bytes": int(f.stat().st_size),
                },
            )
        )
    candidates.sort(key=lambda x: x[0])
    seen_names: set[str] = set()
    out: list[dict[str, Any]] = []
    for _, item in candidates:
        key = item["filename"].lower()
        if key not in seen_names:
            seen_names.add(key)
            out.append(item)
    return out


def _collect_zip_manuals(zip_path: Path) -> list[dict[str, Any]]:
    candidates: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                inner_name = _decode_zip_name(info)
                fname = Path(inner_name).name
                ext = Path(fname).suffix.lower()
                if ext not in DOC_EXTENSIONS:
                    continue
                rank = _manual_priority(fname)
                if rank[0] >= 98:
                    continue
                candidates.append(
                    (
                        rank,
                        {
                            "title": Path(fname).stem,
                            "filename": fname,
                            "source_ref": f"{zip_path}::{inner_name}",
                            "size_bytes": int(info.file_size),
                        },
                    )
                )
    except Exception:
        return []

    candidates.sort(key=lambda x: x[0])
    seen_names: set[str] = set()
    out: list[dict[str, Any]] = []
    for _, item in candidates:
        key = item["filename"].lower()
        if key not in seen_names:
            seen_names.add(key)
            out.append(item)
    return out


def _match_kit_catalog_item(name: str, extra_clues: str = "", default_vendor: str = "") -> dict[str, Any] | None:
    """优先与内置套件目录校准条目匹配单价、分组与型号，其次降级到多品牌词典。"""
    n_name = _norm_key(name)
    n_blob = _norm_key(f"{name} {extra_clues}")
    stripped_name = re.sub(r"野火小智|野火|正点原子|江协科技|江科大|传感器|收发器|模块|检测", " ", name.lower())
    tokens = [t for t in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{2,}", stripped_name) if len(t) >= 2]
    best_score = 0
    best_item: dict[str, Any] | None = None

    for kit in KIT_CATALOG:
        if default_vendor and default_vendor not in ("开源/通用模块", "淘宝/综合套件"):
            vendor_bonus = 45 if kit["vendor"] == default_vendor else -15
        else:
            vendor_bonus = 0
        for item in kit["items"]:
            k_name = _norm_key(item["name"])
            k_model = _norm_key(item.get("model", ""))
            k_hay = _norm_key(item["name"] + " " + item.get("model", ""))
            score = 0
            if n_name == k_name:
                score = 120
            elif k_name and (k_name in n_name or n_name in k_name):
                score = 90
            else:
                hits = sum(1 for t in tokens if t in k_hay)
                if hits:
                    score = hits * 42
                elif k_model and len(k_model) >= 4 and k_model in n_blob:
                    score = 75
            if score > 0:
                score += vendor_bonus
            if score > best_score:
                best_score = score
                best_item = {**item, "price_source": kit["vendor"]}

    if best_score >= 50:
        return best_item
    return None


def _enrich_module_entry(
    raw_name: str,
    manuals: list[dict[str, Any]],
    default_vendor: str,
    extract_pdf_text: bool,
    max_manuals_per_item: int,
) -> dict[str, Any]:
    clean_name = _clean_module_title(raw_name)
    trimmed_manuals = manuals[:max_manuals_per_item]

    parsed_chips: list[str] = []
    parsed_interfaces: list[str] = []
    extra_text = " ".join(m["filename"] for m in trimmed_manuals)

    if extract_pdf_text and trimmed_manuals:
        try:
            parsed = parse_datasheet_file(trimmed_manuals[0]["source_ref"], max_chars=1800)
            parsed_chips = parsed["chip_codes"]
            parsed_interfaces = parsed["interfaces"]
            extra_text = f"{extra_text} {' '.join(parsed_chips)} {parsed['excerpt'][:400]}"
        except Exception:
            pass

    kit_hit = _match_kit_catalog_item(clean_name, extra_text, default_vendor)
    lc_hit = None
    if kit_hit is None:
        lc = lookup_lcsc_price(f"{default_vendor} {clean_name} {' '.join(parsed_chips[:2])}".strip(), try_online=False)
        lc_hit = lc["matches"][0] if lc["matches"] else None

    if kit_hit is not None:
        final_name = clean_name if len(clean_name) >= 4 else kit_hit["name"]
        model = kit_hit.get("model") or (parsed_chips[0] if parsed_chips else "")
        lcsc_code = kit_hit.get("lcsc_code", "")
        group_name = kit_hit.get("group_name", "其他")
        unit = kit_hit.get("unit", "个")
        unit_price = float(kit_hit.get("unit_price", 0.0))
        price_source = kit_hit.get("price_source") or default_vendor
    elif lc_hit is not None:
        final_name = clean_name
        model = lc_hit.get("model") or (parsed_chips[0] if parsed_chips else "")
        lcsc_code = lc_hit.get("lcsc_code", "")
        group_name = lc_hit.get("suggested_group", "其他")
        unit = lc_hit.get("unit", "个")
        unit_price = float(lc_hit.get("unit_price", 0.0))
        price_source = lc_hit.get("vendor") or default_vendor
    else:
        final_name = clean_name
        model = parsed_chips[0] if parsed_chips else ""
        lcsc_code = ""
        group_name = _guess_group_name(clean_name)
        unit = "个"
        unit_price = 5.0
        price_source = default_vendor or "开源/通用模块"

    return {
        "name": final_name[:120],
        "model": str(model)[:80],
        "lcsc_code": str(lcsc_code).upper()[:32],
        "group_name": group_name,
        "quantity": 1,
        "unit": unit,
        "unit_price": round(unit_price, 2),
        "price_source": price_source,
        "interfaces": parsed_interfaces,
        "manuals": trimmed_manuals,
    }


def _guess_group_name(name: str) -> str:
    low = name.lower()
    if any(k in low for k in ("核心板", "开发板", "扩展板", "flash", "w25q", "stm32", "mspm0", "esp32")):
        return "主控与开发板"
    if any(k in low for k in ("dap", "st-link", "stlink", "串口", "烧录", "下载器", "调试")):
        return "调试工具"
    if any(k in low for k in ("oled", "屏", "蜂鸣器", "rgb", "灯", "编码器", "电位器", "按键")):
        return "显示与交互"
    if any(k in low for k in ("电机", "舵机", "tb6612", "稳压", "降压", "电源")):
        return "电机与电源驱动"
    if any(k in low for k in ("rs485", "can", "线", "面包板", "接插件")):
        return "阻容与接插件"
    return "传感器与视觉"


def scan_hardware_folder(
    folder_path: str,
    inspect_zips: bool = True,
    extract_pdf_text: bool = True,
    paid_price: float | None = None,
    max_manuals_per_item: int = 3,
) -> dict[str, Any]:
    """只读扫描本地硬件/套装资料夹（支持文件夹与未解压 ZIP），提取清单、手册、型号与价格。"""
    root = Path(folder_path).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"资料夹不存在: {folder_path}")

    sample_names = [root.name, root.parent.name] + [p.name for p in list(root.iterdir())[:20]]
    vendor = _detect_explicit_brand(" ".join(sample_names)) or "开源/通用模块"
    generic_subfolders = {"模块资料", "配套模块", "外设模块", "硬件资料"}
    kit_name = root.parent.name if (root.name in generic_subfolders and root.parent.name) else root.name

    discovered_items: list[dict[str, Any]] = []

    # 1. 识别独立的核心板硬件资料目录（如 1-硬件资料）
    hw_dir = next((p for p in root.iterdir() if p.is_dir() and "硬件资料" in p.name), None)
    if hw_dir is not None:
        core_manuals = _collect_dir_manuals(hw_dir)
        core_title = f"{kit_name.split('_')[0]} 核心板"
        if core_manuals:
            stem0 = re.split(r"_(?:规格书|原理图|尺寸图)", core_manuals[0]["filename"])[0]
            core_title = stem0.replace("[", "").replace("]", " ").strip()
        discovered_items.append(
            _enrich_module_entry(core_title, core_manuals, vendor, extract_pdf_text, max_manuals_per_item)
        )

    # 2. 识别 5-配套模块 / 配套模块 / 模块资料（或直接扫描子目录/ZIP）
    mod_dir = next(
        (p for p in root.iterdir() if p.is_dir() and any(k in p.name for k in ("配套模块", "模块资料", "外设模块"))),
        None,
    )
    scan_target = mod_dir if mod_dir is not None else root

    grouped_sources: dict[str, dict[str, Any]] = {}
    for entry in sorted(scan_target.iterdir(), key=lambda p: _natural_sort_key(p.name)):
        name_low = entry.name.lower()
        if (hw_dir is not None and entry == hw_dir) or any(name_low.startswith(sk) for sk in SKIP_FOLDER_PREFIXES) or "硬件资料" in entry.name:
            continue
        if entry.is_dir():
            key = _norm_key(_clean_module_title(entry.name))
            slot = grouped_sources.setdefault(key, {"raw_name": entry.name, "dirs": [], "zips": []})
            slot["dirs"].append(entry)
        elif inspect_zips and entry.is_file() and entry.suffix.lower() == ".zip":
            key = _norm_key(_clean_module_title(entry.stem))
            slot = grouped_sources.setdefault(key, {"raw_name": entry.stem, "dirs": [], "zips": []})
            slot["zips"].append(entry)

    for slot in grouped_sources.values():
        manuals: list[dict[str, Any]] = []
        seen_fn: set[str] = set()
        for d in slot["dirs"]:
            for m in _collect_dir_manuals(d):
                if m["filename"].lower() not in seen_fn:
                    seen_fn.add(m["filename"].lower())
                    manuals.append(m)
        if len(manuals) < max_manuals_per_item:
            for z in slot["zips"]:
                for m in _collect_zip_manuals(z):
                    if m["filename"].lower() not in seen_fn:
                        seen_fn.add(m["filename"].lower())
                        manuals.append(m)
        discovered_items.append(
            _enrich_module_entry(slot["raw_name"], manuals, vendor, extract_pdf_text, max_manuals_per_item)
        )

    for item in discovered_items:
        item["kit_name"] = kit_name

    if paid_price is not None and paid_price > 0 and discovered_items:
        scaled = _scale_items_to_paid_price(discovered_items, float(paid_price))
        for orig, sc in zip(discovered_items, scaled):
            orig["unit_price"] = sc["unit_price"]

    total_est = round(sum(float(i["unit_price"]) * int(i["quantity"]) for i in discovered_items), 2)
    return {
        "folder_path": str(root),
        "kit_name": kit_name,
        "vendor": vendor,
        "item_count": len(discovered_items),
        "estimated_total_price": total_est,
        "items": discovered_items,
    }


def _match_in_part_pool(pool: list[dict[str, Any]], n_code: str, n_model: str, n_name: str) -> str | None:
    for p in pool:
        if n_code and (p.get("lcsc_code") or "").upper() == n_code:
            return p["id"]
    for p in pool:
        if n_model and _norm_key(p.get("model", "")) == n_model:
            return p["id"]
    for p in pool:
        pn = _norm_key(p.get("name", ""))
        if n_name and pn and (n_name == pn or (len(n_name) >= 4 and (n_name in pn or pn in n_name))):
            return p["id"]
    return None


def _match_pushed_part_id(parts: list[dict[str, Any]], item: dict[str, Any]) -> str | None:
    n_code = (item.get("lcsc_code") or "").strip().upper()
    n_model = _norm_key(item.get("model", ""))
    n_name = _norm_key(item.get("name", ""))
    item_kit = (item.get("kit_name") or "").strip()

    if item_kit:
        # 优先在同套装内精准匹配，避免不同套装同名/同型号模块串挂手册
        same_kit = [p for p in parts if (p.get("kit_name") or "").strip() == item_kit]
        hit = _match_in_part_pool(same_kit, n_code, n_model, n_name)
        if hit:
            return hit
        # 仅允许回退到未归属套装的散件，绝不串挂到其他套装
        standalone = [p for p in parts if not (p.get("kit_name") or "").strip()]
        return _match_in_part_pool(standalone, n_code, n_model, n_name)

    standalone = [p for p in parts if not (p.get("kit_name") or "").strip()]
    hit = _match_in_part_pool(standalone, n_code, n_model, n_name)
    if hit:
        return hit
    return _match_in_part_pool(parts, n_code, n_model, n_name)


def push_hardware_to_partbox(
    items: list[dict[str, Any]],
    site_url: str = "",
    username: str = "",
    password: str = "",
    token: str = "",
    act_as_user_id: str = "",
    note: str = "MCP 本地资料夹自动推送",
    merge_existing: bool = True,
    shared: bool = True,
    upload_manuals: bool = True,
    manuals_only: bool = False,
    max_manuals_per_part: int = 3,
    max_file_mb: float = 15.0,
    http_client: Any = None,
) -> dict[str, Any]:
    """将识别到的硬件与本地/ZIP 内数据手册直接推送到远程（或本地）PartBox 网站。"""
    if not items:
        raise ValueError("items 不能为空")

    base_url = (site_url or os.environ.get("PARTBOX_REMOTE_URL") or "").strip().rstrip("/")
    tok = (token or os.environ.get("PARTBOX_TOKEN") or "").strip()
    uname = (username or os.environ.get("PARTBOX_USERNAME") or "").strip()
    pwd = password if password != "" else os.environ.get("PARTBOX_PASSWORD", "")
    act_as = (act_as_user_id or os.environ.get("PARTBOX_ACT_AS") or "").strip()

    if http_client is None and not base_url:
        raise ValueError("未指定 site_url，且未设置环境变量 PARTBOX_REMOTE_URL（例如 http://127.0.0.1:8000）")

    own_client = http_client is None
    client = http_client or httpx.Client(base_url=base_url, timeout=30.0, trust_env=False)
    logged_in_here = False
    manuals_uploaded = 0
    manuals_skipped_existing = 0
    errors: list[str] = []

    try:
        if not tok:
            if not uname:
                raise ValueError("请提供 token（PARTBOX_TOKEN）或 username/password（PARTBOX_USERNAME / PARTBOX_PASSWORD）")
            lr = client.post("/api/auth/login", json={"username": uname, "password": pwd})
            if lr.status_code != 200:
                raise RuntimeError(f"登录 PartBox 失败 ({lr.status_code}): {lr.text}")
            tok = lr.json()["token"]
            logged_in_here = True

        headers: dict[str, str] = {"Authorization": f"Bearer {tok}"}
        if act_as:
            headers["X-PartBox-Act-As"] = act_as

        commit_items = [
            {
                "name": str(it["name"]).strip()[:120],
                "model": str(it.get("model") or "").strip()[:80],
                "lcsc_code": str(it.get("lcsc_code") or "").strip().upper()[:32],
                "group_name": str(it.get("group_name") or "其他").strip()[:40] or "其他",
                "package": str(it.get("package") or "").strip()[:40],
                "voltage": str(it.get("voltage") or "").strip()[:40],
                "quantity": max(1, int(it.get("quantity") or 1)),
                "unit": str(it.get("unit") or "个").strip()[:12] or "个",
                "unit_price": round(max(0.0, float(it.get("unit_price") or 0.0)), 2),
                "price_source": str(it.get("price_source") or "").strip()[:40],
                "kit_name": str(it.get("kit_name") or "").strip()[:120],
            }
            for it in items
            if str(it.get("name") or "").strip()
        ]

        if manuals_only:
            commit_res = {"created_count": 0, "merged_count": 0, "total_added_qty": 0}
        else:
            cr = client.post(
                "/api/import/commit",
                headers=headers,
                json={
                    "shared": shared,
                    "note": note,
                    "merge_existing": merge_existing,
                    "items": commit_items,
                },
            )
            if cr.status_code != 200:
                raise RuntimeError(f"批量推送硬件失败 ({cr.status_code}): {cr.text}")
            commit_res = cr.json()

        if (upload_manuals or manuals_only) and any(it.get("manuals") for it in items):
            pr = client.get("/api/parts", params={"scope": "mine"}, headers=headers)
            if pr.status_code != 200:
                errors.append(f"读取已入库硬件列表失败 ({pr.status_code})")
            else:
                my_parts = pr.json()
                max_bytes = int(max_file_mb * 1024 * 1024)
                for it in items:
                    man_list = (it.get("manuals") or [])[:max_manuals_per_part]
                    if not man_list:
                        continue
                    pid = _match_pushed_part_id(my_parts, it)
                    if not pid:
                        errors.append(f"未定位到「{it.get('name')}」的线上 ID，跳过手册上传")
                        continue
                    existing_resp = client.get(f"/api/parts/{pid}/manuals", headers=headers)
                    existing_names = {
                        m["filename"].lower()
                        for m in (existing_resp.json() if existing_resp.status_code == 200 else [])
                    }
                    for m in man_list:
                        src_ref = str(m.get("source_ref") or m.get("path") or "").strip()
                        if not src_ref:
                            continue
                        try:
                            fname, data = _read_source_bytes(src_ref)
                        except Exception as exc:
                            errors.append(f"读取手册 {src_ref} 失败: {exc}")
                            continue
                        if fname.lower() in existing_names:
                            manuals_skipped_existing += 1
                            continue
                        if len(data) > max_bytes:
                            errors.append(f"手册 {fname} ({len(data)} bytes) 超过 {max_file_mb}MB 上限，已跳过")
                            continue
                        ctype, _ = mimetypes.guess_type(fname)
                        up_headers = {**headers, "Content-Type": ctype or "application/octet-stream"}
                        up = client.post(
                            f"/api/parts/{pid}/manuals",
                            params={"filename": fname, "title": m.get("title") or Path(fname).stem},
                            headers=up_headers,
                            content=data,
                        )
                        if up.status_code in (200, 201):
                            manuals_uploaded += 1
                            existing_names.add(fname.lower())
                        else:
                            errors.append(f"上传手册 {fname} 失败 ({up.status_code}): {up.text}")

        return {
            "site_url": base_url or "injected-client",
            "created_count": commit_res.get("created_count", 0),
            "merged_count": commit_res.get("merged_count", 0),
            "total_added_qty": commit_res.get("total_added_qty", 0),
            "manuals_uploaded": manuals_uploaded,
            "manuals_skipped_existing": manuals_skipped_existing,
            "errors": errors,
        }
    finally:
        if logged_in_here and tok:
            try:
                client.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok}"})
            except Exception:
                pass
        if own_client:
            client.close()
