"""订单 / BOM 文本与 CSV/TSV 智能解析器（V2：支持立创编号提取与自动参考价补全）。"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from backend.lcsc import lookup_lcsc_price

GROUP_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("主控与开发板", ("stm32", "esp32", "esp8266", "mspm0", "arduino", "rp2040", "ch32", "mcu", "单片机", "开发板", "核心板", "最小系统")),
    ("传感器与视觉", ("ntc", "dht", "mpu", "imu", "k230", "openmv", "hc-sr", "vl53", "ina226", "sht", "bmp", "bme", "传感器", "视觉", "热敏", "温湿度", "陀螺仪", "超声", "灰度", "巡线")),
    ("显示与交互", ("oled", "lcd", "tft", "ssd1306", "st7789", "ili9341", "数码管", "蜂鸣器", "按键", "旋钮", "编码器", "显示屏", "屏幕")),
    ("电机与电源驱动", ("tb6612", "l298", "drv", "ams1117", "lm2596", "xl4015", "tp4056", "buck", "boost", "ldo", "稳压", "降压", "升压", "驱动", "舵机", "电机", "云台", "继电器", "mos")),
    ("阻容与接插件", ("电阻", "电容", "电感", "二极管", "三极管", "led", "晶振", "0402", "0603", "0805", "1206", "kω", "uf", "nf", "pf", "杜邦线", "排针", "排母", "xh2.54", "jst", "type-c", "端子", "插座")),
    ("调试工具", ("st-link", "stlink", "j-link", "jlink", "dap", "ch340", "cp2102", "ft232", "逻辑分析仪", "万用表", "烙铁", "焊锡", "烧录器", "面包板")),
]

VOLTAGE_RE = re.compile(r"\b(\d+(?:\.\d+)?\s*[~～-]\s*\d+(?:\.\d+)?\s*[vV]|\d+(?:\.\d+)?\s*[vV])\b")
PACKAGE_RE = re.compile(
    r"\b(0402|0603|0805|1206|SOT-23|SOT-223|SOIC-\d+|SSOP-\d+|LQFP-\d+|QFN-\d+|DIP-\d+|TO-220|TO-263|TO-92)\b",
    re.IGNORECASE,
)
LCSC_CODE_RE = re.compile(r"\b(C\d{4,9})\b", re.IGNORECASE)
MODEL_RE = re.compile(r"\b([A-Za-z]{2,}[A-Za-z0-9_-]*\d[A-Za-z0-9._-]*)\b")


def infer_group_name(text: str) -> str:
    low = text.lower()
    for grp, keywords in GROUP_RULES:
        if any(kw in low for kw in keywords):
            return grp
    if "模块" in low:
        return "传感器与视觉"
    return "阻容与接插件"


def _extract_voltage(text: str) -> str:
    m = VOLTAGE_RE.search(text)
    if not m:
        return ""
    return re.sub(r"\s+", "", m.group(1)).upper()


def _extract_package(text: str) -> str:
    m = PACKAGE_RE.search(text)
    if m:
        return m.group(1).upper()
    if "模块" in text or "板" in text:
        return "模块"
    return ""


def _extract_lcsc(text: str) -> str:
    m = LCSC_CODE_RE.search(text)
    return m.group(1).upper() if m else ""


def _extract_model(text: str, lcsc_code: str = "") -> str:
    for m in MODEL_RE.finditer(text):
        tok = m.group(1)
        low = tok.lower()
        if lcsc_code and tok.upper() == lcsc_code:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?v", low) or re.fullmatch(r"x\d+", low):
            continue
        if low in {"0402", "0603", "0805", "1206"}:
            continue
        return tok
    return ""


def _enrich_with_lcsc(item: dict[str, Any]) -> dict[str, Any]:
    q = item["lcsc_code"] or item["model"] or item["name"]
    if not q:
        return item
    res = lookup_lcsc_price(q, try_online=False)
    if res["matches"]:
        hit = res["matches"][0]
        if not item["lcsc_code"]:
            item["lcsc_code"] = hit["lcsc_code"]
        if item["unit_price"] == 0.0:
            item["unit_price"] = hit["unit_price"]
        if not item["voltage"] and hit.get("voltage"):
            item["voltage"] = hit["voltage"]
        if not item["package"] and hit.get("package"):
            item["package"] = hit["package"]
    return item


def _parse_csv_or_tsv(lines: list[str]) -> list[dict[str, Any]] | None:
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty:
        return []
    first = non_empty[0]
    delim = "\t" if "\t" in first else ("," if "," in first else None)
    if delim is None:
        return None
    delim_lines = sum(1 for ln in non_empty if delim in ln)
    if delim_lines < max(1, len(non_empty) // 2):
        return None

    reader = csv.reader(io.StringIO("\n".join(non_empty)), delimiter=delim)
    rows = [[cell.strip() for cell in row] for row in reader if any(c.strip() for c in row)]
    if not rows:
        return []

    header = [c.lower() for c in rows[0]]
    has_header = any(
        any(k in col for k in ("名称", "品名", "物料", "器件", "name", "comment", "part", "数量", "qty", "quantity", "单价", "price", "编号", "lcsc"))
        for col in header
    )

    col_map: dict[str, int] = {}
    data_rows = rows
    if has_header:
        data_rows = rows[1:]
        for idx, col in enumerate(header):
            if any(k in col for k in ("名称", "品名", "物料", "器件", "name", "comment", "part")) and "name" not in col_map:
                col_map["name"] = idx
            elif any(k in col for k in ("型号", "规格", "model", "spec", "value")) and "model" not in col_map:
                col_map["model"] = idx
            elif any(k in col for k in ("立创", "编号", "lcsc", "supplier part")) and "lcsc" not in col_map:
                col_map["lcsc"] = idx
            elif any(k in col for k in ("数量", "qty", "quantity", "count")) and "qty" not in col_map:
                col_map["qty"] = idx
            elif any(k in col for k in ("单价", "价格", "price", "cost")) and "price" not in col_map:
                col_map["price"] = idx
            elif any(k in col for k in ("电压", "电平", "volt")) and "voltage" not in col_map:
                col_map["voltage"] = idx
            elif any(k in col for k in ("封装", "package", "footprint")) and "package" not in col_map:
                col_map["package"] = idx

    results: list[dict[str, Any]] = []
    for row in data_rows:
        if not row:
            continue
        if has_header and col_map:
            name = row[col_map["name"]] if "name" in col_map and col_map["name"] < len(row) else row[0]
            model = row[col_map["model"]] if "model" in col_map and col_map["model"] < len(row) else ""
            lcsc = row[col_map["lcsc"]] if "lcsc" in col_map and col_map["lcsc"] < len(row) else ""
            qty_raw = row[col_map["qty"]] if "qty" in col_map and col_map["qty"] < len(row) else "1"
            price_raw = row[col_map["price"]] if "price" in col_map and col_map["price"] < len(row) else "0"
            voltage = row[col_map["voltage"]] if "voltage" in col_map and col_map["voltage"] < len(row) else ""
            package = row[col_map["package"]] if "package" in col_map and col_map["package"] < len(row) else ""
        else:
            name = row[0]
            model = row[1] if len(row) > 1 else ""
            qty_raw = row[2] if len(row) > 2 else "1"
            price_raw = row[3] if len(row) > 3 else "0"
            extra = " ".join(row[4:])
            lcsc = _extract_lcsc(" ".join(row))
            voltage = _extract_voltage(extra or " ".join(row))
            package = _extract_package(extra or " ".join(row))

        name = name.strip()[:120]
        if not name:
            continue

        qty_m = re.search(r"\d+", qty_raw)
        qty = max(1, int(qty_m.group(0))) if qty_m else 1
        price_m = re.search(r"\d+(?:\.\d+)?", price_raw.replace("¥", "").replace("￥", ""))
        price = round(float(price_m.group(0)), 2) if price_m else 0.0

        combined = f"{name} {model} {voltage} {package}"
        lcsc_code = (_extract_lcsc(lcsc) or _extract_lcsc(combined))[:32]
        item = {
            "name": name,
            "model": (model or _extract_model(name, lcsc_code))[:80],
            "lcsc_code": lcsc_code,
            "group_name": infer_group_name(combined),
            "package": (package or _extract_package(combined))[:40],
            "voltage": (voltage or _extract_voltage(combined))[:40],
            "quantity": qty,
            "unit": "个",
            "unit_price": price,
        }
        results.append(_enrich_with_lcsc(item))
    return results


def _parse_freeform_line(line: str) -> dict[str, Any] | None:
    s = re.sub(r"^\s*(?:\d+[.、\)]|[-*•])\s*", "", line).strip()
    if not s or set(s) <= {"-", "=", "_", " ", "|"}:
        return None

    qty = 1
    cleaned = s
    for pat in (
        r"(?:[xX×\*]\s*(\d+))",
        r"(\d+)\s*(?:个|块|片|颗|只|袋|根|条|套|pcs)\b",
        r"(?:数量[:：\s]*(\d+))",
    ):
        m = re.search(pat, cleaned, re.IGNORECASE)
        if m:
            qty = max(1, int(m.group(1)))
            cleaned = cleaned[: m.start()] + " " + cleaned[m.end() :]
            break

    unit_price = 0.0
    for pat in (
        r"(?:[¥￥]\s*(\d+(?:\.\d+)?))",
        r"(?:单价[:：\s]*(\d+(?:\.\d+)?)\s*元?)",
        r"(?:(\d+(?:\.\d+)?)\s*元)",
    ):
        m = re.search(pat, cleaned)
        if m:
            unit_price = round(float(m.group(1)), 2)
            cleaned = cleaned[: m.start()] + " " + cleaned[m.end() :]
            break

    lcsc_code = _extract_lcsc(s)
    voltage = _extract_voltage(s)
    package = _extract_package(s)
    model = _extract_model(s, lcsc_code)

    name = re.sub(r"\s+", " ", cleaned).strip(" ,;；，、|") or s[:80]
    item = {
        "name": name[:120],
        "model": model[:80],
        "lcsc_code": lcsc_code[:32],
        "group_name": infer_group_name(s),
        "package": package[:40],
        "voltage": voltage[:40],
        "quantity": qty,
        "unit": "个",
        "unit_price": unit_price,
    }
    return _enrich_with_lcsc(item)


def parse_order_text(raw_text: str) -> list[dict[str, Any]]:
    """解析订单/BOM文本或CSV/TSV为标准化物料列表（含立创参考价补全）。"""
    lines = raw_text.splitlines()
    csv_result = _parse_csv_or_tsv(lines)
    if csv_result is not None:
        return csv_result

    items: list[dict[str, Any]] = []
    for line in lines:
        parsed = _parse_freeform_line(line)
        if parsed is not None:
            items.append(parsed)
    return items
