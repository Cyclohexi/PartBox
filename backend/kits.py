"""主流电赛与 STM32 入门硬件套装目录、AI 拆解估价及按实付总价自动分摊引擎。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from backend.ai_advisor import _call_online_llm, _record_ai_log, load_user_ai_config
from backend.lcsc import build_vendor_links

KIT_RESOLVE_SYSTEM_PROMPT = """你是一位精通中国嵌入式与电赛采购（野火电子、江协科技/江科大、正点原子、立创开发板、淘宝电子套件）的硬件顾问。
用户购买了一个「硬件套装/套件」，请估算该套装当前在淘宝/官方店的参考总价，并将其拆解为可在实验室长期复用的单个器件清单，方便一键批量导入 PartBox 资产库。

请严格返回纯 JSON（不要输出任何 Markdown 围栏以外的多余文字）：
{
  "kit_name": "规范化套装名称",
  "vendor": "野火电子 / 江协科技 / 正点原子 / 立创开发板 / 其他",
  "kit_price": 149.0,
  "price_range": "¥130 ~ ¥165",
  "summary": "1-2句说明套装核心配置与适用场景",
  "items": [
    {
      "name": "器件名称",
      "model": "型号规格",
      "lcsc_code": "",
      "group_name": "主控与开发板 / 传感器与视觉 / 显示与交互 / 电机与电源驱动 / 阻容与接插件 / 调试工具",
      "quantity": 1,
      "unit": "块",
      "unit_price": 12.0,
      "price_source": "野火电子"
    }
  ]
}
注意：items 中各器件 `unit_price * quantity` 之和应尽量接近 `kit_price`；核心主控、下载器、屏幕、常用传感器与面包板/线材请分条列出，便于后续项目装配与 BOM 复用。"""


KIT_CATALOG: list[dict[str, Any]] = [
    {
        "id": "kit_ebf_xiaozhi_pro",
        "name": "野火小智 7天入门 STM32 高级版",
        "vendor": "野火电子",
        "kit_price": 149.0,
        "price_range": "¥130 ~ ¥199",
        "summary": "已按野火小智 STM32F103C8_HAL库实战资料（1-硬件资料 + 5-配套模块）精准校准为 29 项真实配套硬件，覆盖双USB核心板、扩展板、小智DAP下载器、OLED、TB6612电机驱动、ESP8266/CAN/RS485及各类传感器。",
        "aliases": [
            "野火小智7天入门stm32高级版",
            "野火小智高级版",
            "野火7天入门stm32",
            "野火小智39件套",
            "野火小智套件",
            "小智7天入门",
            "野火小智",
        ],
        "items": [
            {"name": "野火小智 STM32F103C8 核心板（双USB款）", "model": "EBF-XIAOZHI-F103C8T6", "group_name": "主控与开发板", "quantity": 1, "unit": "块", "unit_price": 10.8},
            {"name": "野火小智 STM32F103C8T6 扩展板", "model": "EBF-XIAOZHI-EXT", "group_name": "主控与开发板", "quantity": 1, "unit": "块", "unit_price": 12.0},
            {"name": "野火小智 Flash 存储 W25Q64 模块", "model": "W25Q64", "group_name": "主控与开发板", "quantity": 1, "unit": "个", "unit_price": 4.2},
            {"name": "野火【DAP小智款下载器】", "model": "EBF-DAP-XIAOZHI", "group_name": "调试工具", "quantity": 1, "unit": "个", "unit_price": 18.0},
            {"name": "USB转串口模块", "model": "USB-TTL-CH340", "group_name": "调试工具", "quantity": 1, "unit": "个", "unit_price": 4.0},
            {"name": "野火小智 WIFI ESP8266-12F 模块", "model": "ESP8266-12F", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 7.5},
            {"name": "野火小智 TTL转RS485 模块", "model": "EBF-TTL-RS485", "group_name": "阻容与接插件", "quantity": 1, "unit": "个", "unit_price": 4.0},
            {"name": "野火小智 CAN 收发器模块", "model": "EBF-CAN-Transceiver", "group_name": "阻容与接插件", "quantity": 1, "unit": "个", "unit_price": 4.5},
            {"name": "野火小智 0.96寸 OLED 屏", "model": "EBF-OLED-096-I2C", "group_name": "显示与交互", "quantity": 1, "unit": "块", "unit_price": 7.5},
            {"name": "野火小智 有源蜂鸣器模块", "model": "EBF-Buzzer", "group_name": "显示与交互", "quantity": 1, "unit": "个", "unit_price": 2.0},
            {"name": "野火小智 三色 RGB 灯模块 (WS2813E)", "model": "WS2813E-RGB", "group_name": "显示与交互", "quantity": 1, "unit": "个", "unit_price": 3.0},
            {"name": "野火小智 旋钮编码器模块", "model": "EBF-EC11-Encoder", "group_name": "显示与交互", "quantity": 1, "unit": "个", "unit_price": 3.5},
            {"name": "野火小智 电位器模块", "model": "EBF-Potentiometer", "group_name": "显示与交互", "quantity": 1, "unit": "个", "unit_price": 2.5},
            {"name": "野火小智 TB6612FNG 电机驱动模块", "model": "TB6612FNG", "group_name": "电机与电源驱动", "quantity": 1, "unit": "块", "unit_price": 6.5},
            {"name": "舵机模块 (SG90)", "model": "SG90-180", "group_name": "电机与电源驱动", "quantity": 1, "unit": "个", "unit_price": 5.5},
            {"name": "野火小智 光敏电阻传感器模块", "model": "EBF-LDR", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 2.5},
            {"name": "野火小智 热敏电阻传感器模块", "model": "EBF-NTC", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 2.5},
            {"name": "野火小智 循迹（反射式红外）模块", "model": "EBF-IR-Track", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 2.5},
            {"name": "野火小智 火焰检测模块", "model": "EBF-Flame", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 2.5},
            {"name": "野火小智 DHT11 温湿度传感器模块", "model": "EBF-DHT11", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 3.5},
            {"name": "野火小智 超声波测距模块", "model": "HC-SR04", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 3.5},
            {"name": "野火小智 激光测距模块 (VL53L0X)", "model": "VL53L0X", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 6.5},
            {"name": "野火小智 姿态传感器 MPU6050 模块", "model": "MPU-6050", "group_name": "传感器与视觉", "quantity": 1, "unit": "块", "unit_price": 5.5},
            {"name": "野火小智 气压传感器模块 (BMP280)", "model": "BMP280", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 4.5},
            {"name": "野火小智 心率血氧检测模块 (MAX30102)", "model": "MAX30102", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 5.5},
            {"name": "野火小智 MQ135 空气检测模块", "model": "MQ135", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 3.5},
            {"name": "野火小智 MQ2 烟雾检测模块", "model": "MQ2", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 3.5},
            {"name": "野火小智 雨量/土壤湿度模块", "model": "EBF-Rain-Soil", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 2.5},
            {"name": "串口型雷达模块", "model": "UART-Radar", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 5.0},
        ],
    },
    {
        "id": "kit_jiangxie_stm32",
        "name": "江协科技 STM32 入门教程配套套件",
        "vendor": "江协科技",
        "kit_price": 98.0,
        "price_range": "¥88 ~ ¥128",
        "summary": "已按江协科技 STM32 资料（模块资料 1~14）校准为 14 项真实配套硬件：C8T6 核心板、ST-Link V2、有源蜂鸣器、光敏/热敏/反射/对射红外、OLED、TB6612、SG90 舵机、旋转编码器、CH340、MPU6050、W25QXX Flash。",
        "aliases": [
            "江协科技stm32",
            "江科大stm32",
            "江协stm32配套",
            "江科大配套硬件",
            "江协科技配套套件",
            "江协科技发配套stm32硬件",
            "科协电子stm32",
            "江科大套件",
            "江协套件",
        ],
        "items": [
            {"name": "STM32F103C8T6 核心板（江协科技）", "model": "STM32F103C8T6-JX", "group_name": "主控与开发板", "quantity": 1, "unit": "块", "unit_price": 14.0},
            {"name": "ST-Link V2 下载器", "model": "ST-LINK/V2-Mini", "group_name": "调试工具", "quantity": 1, "unit": "个", "unit_price": 15.0},
            {"name": "有源蜂鸣器模块", "model": "Buzzer-Active", "group_name": "显示与交互", "quantity": 1, "unit": "个", "unit_price": 3.0},
            {"name": "光敏电阻传感器模块", "model": "LDR-Module", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 3.5},
            {"name": "热敏电阻传感器模块", "model": "NTC-Module", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 3.5},
            {"name": "反射式红外传感器模块 (TCRT5000)", "model": "TCRT5000", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 4.0},
            {"name": "对射式红外传感器模块 (ITR9606)", "model": "ITR9606", "group_name": "传感器与视觉", "quantity": 1, "unit": "个", "unit_price": 4.0},
            {"name": "0.96寸 OLED 显示屏 (SSD1306)", "model": "SSD1306-4Pin-I2C", "group_name": "显示与交互", "quantity": 1, "unit": "块", "unit_price": 10.0},
            {"name": "TB6612FNG 电机驱动模块", "model": "TB6612FNG", "group_name": "电机与电源驱动", "quantity": 1, "unit": "块", "unit_price": 8.5},
            {"name": "SG90 舵机", "model": "SG90-180", "group_name": "电机与电源驱动", "quantity": 1, "unit": "个", "unit_price": 7.5},
            {"name": "EC11 旋转编码器模块", "model": "EC11-Module", "group_name": "显示与交互", "quantity": 1, "unit": "个", "unit_price": 5.0},
            {"name": "CH340 USB转串口模块", "model": "CH340G", "group_name": "调试工具", "quantity": 1, "unit": "个", "unit_price": 5.0},
            {"name": "MPU6050 陀螺仪加速度计模块", "model": "MPU-6050", "lcsc_code": "C24112", "group_name": "传感器与视觉", "quantity": 1, "unit": "块", "unit_price": 9.0},
            {"name": "W25QXX Flash 闪存模块 (W25Q64)", "model": "W25Q64BV", "group_name": "主控与开发板", "quantity": 1, "unit": "个", "unit_price": 6.0},
        ],
    },
    {
        "id": "kit_ebf_xiaozhi_std",
        "name": "野火小智 7天入门 STM32 标准版",
        "vendor": "野火电子",
        "kit_price": 79.0,
        "price_range": "¥68 ~ ¥92",
        "summary": "野火 STM32F103C8T6 入门精简版套件，含双 USB 核心板、CMSIS-DAP 下载器、OLED 与基础 GPIO/传感器配件。",
        "aliases": [
            "野火小智标准版",
            "野火小智基础版",
            "野火7天入门标准版",
        ],
        "items": [
            {"name": "野火小智 STM32F103C8T6 核心板（双USB款）", "model": "EBF-XIAOZHI-F103C8T6", "group_name": "主控与开发板", "quantity": 1, "unit": "块", "unit_price": 12.0},
            {"name": "野火 CMSIS-DAP 高速仿真下载器", "model": "EBF-CMSIS-DAP", "group_name": "调试工具", "quantity": 1, "unit": "个", "unit_price": 28.0},
            {"name": "0.96寸 OLED 显示屏模块 (SSD1306 I2C)", "model": "SSD1306-4Pin-I2C", "group_name": "显示与交互", "quantity": 1, "unit": "块", "unit_price": 10.0},
            {"name": "400孔面包板", "model": "Breadboard-400", "group_name": "阻容与接插件", "quantity": 1, "unit": "块", "unit_price": 7.0},
            {"name": "光敏/热敏/按键/LED 基础实验包", "model": "Basic-Sensor-Pack", "group_name": "传感器与视觉", "quantity": 1, "unit": "套", "unit_price": 12.0},
            {"name": "Type-C 数据线 + 杜邦线 + 收纳盒", "model": "Cable-Dupont-Std", "group_name": "阻容与接插件", "quantity": 1, "unit": "套", "unit_price": 10.0},
        ],
    },
    {
        "id": "kit_atk_elite_stm32",
        "name": "正点原子 精英 STM32F103ZET6 开发板套餐",
        "vendor": "正点原子",
        "kit_price": 218.0,
        "price_range": "¥198 ~ ¥238",
        "summary": "正点原子 STM32F103ZET6 精英版标配开发板与配套线材遥控附件。",
        "aliases": [
            "正点原子精英套装",
            "正点原子精英版套餐",
            "正点原子精英开发板",
        ],
        "items": [
            {"name": "正点原子 精英 STM32F103ZET6 开发板", "model": "ATK-ELITE-STM32F103", "group_name": "主控与开发板", "quantity": 1, "unit": "块", "unit_price": 188.0},
            {"name": "正点原子配套排针/跳线帽/红外遥控/USB线包", "model": "ATK-ACC-Pack", "group_name": "阻容与接插件", "quantity": 1, "unit": "套", "unit_price": 30.0},
        ],
    },
    {
        "id": "kit_lcsc_tmx_edc",
        "name": "立创·天猛星 MSPM0G3507 电赛小车核心套件",
        "vendor": "立创开发板",
        "kit_price": 169.0,
        "price_range": "¥150 ~ ¥190",
        "summary": "全国大学生电子设计竞赛 TI 题型经典小车硬件组合：天猛星 MSPM0G3507 + 编码器电机 + 灰度巡线 + 陀螺仪 + 降压 + OLED。",
        "aliases": [
            "天猛星套件",
            "天猛星小车套件",
            "mspm0电赛小车套件",
            "立创天猛星套装",
        ],
        "items": [
            {"name": "立创·天猛星 MSPM0G3507 开发板", "model": "LCKFB-TMX-MSPM0G3507", "lcsc_code": "C42378531", "group_name": "主控与开发板", "quantity": 1, "unit": "块", "unit_price": 49.9},
            {"name": "TB6612FNG 双路电机驱动模块", "model": "TB6612FNG", "lcsc_code": "C88224", "group_name": "电机与电源驱动", "quantity": 1, "unit": "块", "unit_price": 8.2},
            {"name": "JGB37-520 编码器直流减速电机", "model": "JGB37-520-12V", "group_name": "电机与电源驱动", "quantity": 2, "unit": "个", "unit_price": 36.0},
            {"name": "八路灰度巡线传感器模块", "model": "8CH-Grayscale", "group_name": "传感器与视觉", "quantity": 1, "unit": "条", "unit_price": 19.0},
            {"name": "MPU-6050 六轴陀螺仪模块", "model": "MPU-6050", "lcsc_code": "C24112", "group_name": "传感器与视觉", "quantity": 1, "unit": "块", "unit_price": 7.8},
            {"name": "LM2596S 可调降压稳压模块", "model": "LM2596S-ADJ", "lcsc_code": "C347420", "group_name": "电机与电源驱动", "quantity": 1, "unit": "块", "unit_price": 4.2},
            {"name": "0.96寸 OLED 显示屏 (SSD1306 I2C)", "model": "SSD1306-4Pin-I2C", "group_name": "显示与交互", "quantity": 1, "unit": "块", "unit_price": 7.9},
        ],
    },
]


def _norm(text: str) -> str:
    return re.sub(r"[\s_\-（）()\[\]【】·,，/]+", "", (text or "").lower())


def list_builtin_kits() -> list[dict[str, Any]]:
    return [
        {
            "id": k["id"],
            "name": k["name"],
            "vendor": k["vendor"],
            "kit_price": k["kit_price"],
            "price_range": k["price_range"],
            "item_count": len(k["items"]),
            "summary": k["summary"],
        }
        for k in KIT_CATALOG
    ]


def _normalize_kit_items(
    raw_items: list[dict[str, Any]],
    default_vendor: str,
    default_kit_name: str = "",
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in raw_items:
        name = str(raw.get("name") or "").strip()[:120]
        if not name:
            continue
        qty = max(1, int(raw.get("quantity") or 1))
        try:
            uprice = round(max(0.0, float(raw.get("unit_price") or 0.0)), 2)
        except (TypeError, ValueError):
            uprice = 0.0
        out.append(
            {
                "name": name,
                "model": str(raw.get("model") or "").strip()[:80],
                "lcsc_code": str(raw.get("lcsc_code") or "").strip().upper()[:32],
                "group_name": str(raw.get("group_name") or "其他").strip()[:40] or "其他",
                "package": str(raw.get("package") or "").strip()[:40],
                "voltage": str(raw.get("voltage") or "").strip()[:40],
                "quantity": qty,
                "unit": str(raw.get("unit") or "个").strip()[:12] or "个",
                "unit_price": uprice,
                "price_source": str(raw.get("price_source") or default_vendor).strip()[:40],
                "kit_name": str(raw.get("kit_name") or default_kit_name).strip()[:120],
            }
        )
    return out


def _scale_items_to_paid_price(items: list[dict[str, Any]], paid_price: float) -> list[dict[str, Any]]:
    if paid_price <= 0 or not items:
        return items
    total_orig = sum(float(i["unit_price"]) * int(i["quantity"]) for i in items)
    total_qty = sum(int(i["quantity"]) for i in items)
    scaled: list[dict[str, Any]] = []
    if total_orig <= 0:
        per_unit = round(paid_price / max(1, total_qty), 2)
        for item in items:
            scaled.append({**item, "unit_price": per_unit})
        return scaled

    factor = paid_price / total_orig
    for item in items:
        scaled.append({**item, "unit_price": round(float(item["unit_price"]) * factor, 2)})
    return scaled


def _match_builtin_kit(kit_id: str | None, query: str) -> dict[str, Any] | None:
    if kit_id:
        for k in KIT_CATALOG:
            if k["id"] == kit_id:
                return k
    q_norm = _norm(query)
    if not q_norm:
        return None

    q_low = query.lower()
    best_score = 0
    best_kit: dict[str, Any] | None = None

    for k in KIT_CATALOG:
        k_norm = _norm(k["name"])
        aliases_norm = [_norm(a) for a in k.get("aliases", [])]
        score = 0
        if q_norm == k_norm or q_norm in aliases_norm:
            score = 120
        else:
            for a_norm in aliases_norm:
                if a_norm and a_norm in q_norm:
                    score = max(score, 90 + len(a_norm) // 3)
                elif a_norm and len(q_norm) >= 4 and q_norm in a_norm:
                    score = max(score, 75)

        v_norm = _norm(k["vendor"])
        if v_norm and v_norm in q_norm:
            score += 30
        if "江协" in q_norm or "江科大" in q_norm or "科协电子" in q_norm:
            if k["id"] == "kit_jiangxie_stm32":
                score += 60
        if "野火" in q_norm and "小智" in q_norm:
            if k["vendor"] == "野火电子":
                score += 30
        if "高级版" in q_norm or "高配" in q_norm or "39件" in q_norm:
            if k["id"] == "kit_ebf_xiaozhi_pro":
                score += 45
            elif k["id"] == "kit_ebf_xiaozhi_std":
                score -= 20
        if "标准版" in q_norm or "基础版" in q_norm:
            if k["id"] == "kit_ebf_xiaozhi_std":
                score += 45
            elif k["id"] == "kit_ebf_xiaozhi_pro":
                score -= 20
        if "天猛星" in q_low and k["id"] == "kit_lcsc_tmx_edc":
            score += 45
        if ("正点原子" in q_low or "alientek" in q_low) and "精英" in q_low and k["id"] == "kit_atk_elite_stm32":
            score += 50

        if score >= 55 and score > best_score:
            best_score = score
            best_kit = k

    return best_kit


def _build_kit_vendor_links(kit_name: str, vendor: str) -> list[dict[str, str]]:
    links = build_vendor_links(kit_name, preferred_vendor=vendor)
    if vendor == "江协科技":
        q = kit_name if ("江协" in kit_name or "江科大" in kit_name) else f"江协科技 {kit_name}".strip()
        links.insert(
            0,
            {
                "vendor": "江协科技",
                "label": "搜江协科技参考价 ↗",
                "url": f"https://s.taobao.com/search?q={quote(q)}",
            },
        )
    return links


async def resolve_hardware_kit(
    kit_id: str | None = None,
    query: str = "",
    paid_price: float | None = None,
    use_ai: bool = True,
    user_id: str = "usr_me",
) -> dict[str, Any]:
    """查询硬件套装参考价并拆解为可批量入库的单品清单。"""
    q = (query or "").strip()
    matched = _match_builtin_kit(kit_id, q)

    if matched is not None:
        items = _normalize_kit_items(matched["items"], matched["vendor"], matched["name"])
        kit_price = float(matched["kit_price"])
        price_range = str(matched["price_range"])
        if paid_price is not None and paid_price > 0:
            items = _scale_items_to_paid_price(items, float(paid_price))
            kit_price = round(float(paid_price), 2)
            price_range = f"按实付总价 ¥{kit_price:.2f} 均摊"
        return {
            "provider": "builtin-kit-catalog",
            "model": "partbox-kit-v2",
            "kit_id": matched["id"],
            "kit_name": matched["name"],
            "vendor": matched["vendor"],
            "kit_price": kit_price,
            "price_range": price_range,
            "summary": matched["summary"],
            "items": items,
            "vendor_links": _build_kit_vendor_links(matched["name"], matched["vendor"]),
            "fallback_reason": "",
        }

    settings = load_user_ai_config(user_id)
    ai_mode = settings.get("ai_mode", "auto")
    api_key = (settings.get("api_key") or "").strip()
    fallback_reason = ""

    if use_ai and ai_mode != "offline" and api_key and q:
        try:
            parsed, pt, ct = await _call_online_llm(
                KIT_RESOLVE_SYSTEM_PROMPT,
                {"query": q, "paid_price": paid_price},
                settings,
            )
            vendor = str(parsed.get("vendor") or "其他").strip()
            kit_name = str(parsed.get("kit_name") or q).strip()
            try:
                est_total = round(max(0.0, float(parsed.get("kit_price") or 0.0)), 2)
            except (TypeError, ValueError):
                est_total = 0.0
            items = _normalize_kit_items(parsed.get("items") or [], vendor, kit_name)
            if not est_total and items:
                est_total = round(sum(i["unit_price"] * i["quantity"] for i in items), 2)
            price_range = str(parsed.get("price_range") or (f"¥{est_total:.2f}" if est_total > 0 else ""))
            if paid_price is not None and paid_price > 0 and items:
                items = _scale_items_to_paid_price(items, float(paid_price))
                est_total = round(float(paid_price), 2)
                price_range = f"按实付总价 ¥{est_total:.2f} 均摊"

            model_name = settings.get("model") or "deepseek-chat"
            _record_ai_log("kit_resolve", "openai-compatible", model_name, "kit-resolve", kit_name, pt, ct, owner_id=user_id)
            if items:
                return {
                    "provider": "openai-compatible",
                    "model": model_name,
                    "kit_id": "",
                    "kit_name": kit_name,
                    "vendor": vendor,
                    "kit_price": est_total,
                    "price_range": price_range,
                    "summary": str(parsed.get("summary") or f"已由在线 AI 拆解「{kit_name}」为 {len(items)} 项可复用硬件。"),
                    "items": items,
                    "vendor_links": _build_kit_vendor_links(kit_name, vendor),
                    "fallback_reason": "",
                }
        except Exception as exc:
            fallback_reason = f"在线模型拆解失败，已使用本地套装识别兜底（{exc.__class__.__name__}）"

    # 未命中内置且无在线 AI 时，提供基础通用核心套件结构方便用户微调后一键导入
    inferred_vendor = (
        "野火电子" if any(k in q.lower() for k in ("野火", "embedfire", "小智"))
        else ("江协科技" if any(k in q for k in ("江协", "江科大", "科协"))
        else ("正点原子" if any(k in q.lower() for k in ("正点", "alientek"))
        else ("立创开发板" if "立创" in q or "天猛星" in q else "淘宝/综合套件")))
    )
    kit_name = q or "自定义 STM32 学习套件"
    est_total = round(float(paid_price), 2) if (paid_price is not None and paid_price > 0) else 99.0
    fallback_items = _normalize_kit_items(
        [
            {"name": f"{kit_name} 主控核心板", "model": "MCU-Board", "group_name": "主控与开发板", "quantity": 1, "unit": "块", "unit_price": round(est_total * 0.45, 2)},
            {"name": f"{kit_name} 仿真下载器", "model": "DAP/ST-Link", "group_name": "调试工具", "quantity": 1, "unit": "个", "unit_price": round(est_total * 0.2, 2)},
            {"name": f"{kit_name} 配套传感器与线材包", "model": "Sensor-Accessory-Kit", "group_name": "传感器与视觉", "quantity": 1, "unit": "套", "unit_price": round(est_total * 0.35, 2)},
        ],
        inferred_vendor,
        kit_name,
    )
    return {
        "provider": "offline-kit-fallback",
        "model": "partbox-kit-v2",
        "kit_id": "",
        "kit_name": kit_name,
        "vendor": inferred_vendor,
        "kit_price": est_total,
        "price_range": f"¥{est_total:.2f}" if (paid_price and paid_price > 0) else "待补充明细或开启在线 AI 拆解",
        "summary": "内置热门套装库未直接命中该冷门套装；已生成基础框架供下方编辑增删，或在「⚙ AI 设置」启用在线大模型后自动识别全套明细。",
        "items": fallback_items,
        "vendor_links": _build_kit_vendor_links(kit_name, inferred_vendor),
        "fallback_reason": fallback_reason,
    }
