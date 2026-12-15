"""AI 硬件复用审查与硬件灵感生成引擎（支持 OpenAI 兼容大模型 + 本地智能兜底）。"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from backend.database import CURRENT_USER_ID, db_session, new_id, utc_now
from backend.lcsc import lookup_lcsc_price


def load_settings() -> dict[str, str]:
    with db_session() as conn:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        return {r["key"]: r["value"] for r in rows}


def load_user_ai_config(user_id: str | None = None) -> dict[str, str]:
    """加载指定用户可用的 AI 模型配置（个人模型优先，其次同队队友共享模型）。"""
    uid = user_id or CURRENT_USER_ID.get() or "usr_me"
    with db_session() as conn:
        pref = conn.execute(
            "SELECT ai_mode, active_model_id FROM user_ai_prefs WHERE user_id = ?",
            (uid,),
        ).fetchone()
        kv = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings").fetchall()}
        ai_mode = (pref["ai_mode"] if pref else None) or kv.get("ai_mode", "auto")
        pref_model_id = pref["active_model_id"] if pref else ""

        eligible = conn.execute(
            """
            SELECT m.*
            FROM ai_models m
            WHERE m.owner_id = ?
               OR (
                   m.shared_with_team = 1 AND m.owner_id IN (
                       SELECT tm2.user_id FROM team_members tm1
                       JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                       WHERE tm1.user_id = ?
                   )
               )
            ORDER BY (CASE WHEN m.owner_id = ? THEN 0 ELSE 1 END), m.is_active DESC, m.created_at ASC
            """,
            (uid, uid, uid),
        ).fetchall()

    chosen = None
    if pref_model_id:
        chosen = next((r for r in eligible if r["id"] == pref_model_id), None)
    if chosen is None:
        chosen = next((r for r in eligible if r["owner_id"] == uid and r["is_active"]), None)
    if chosen is None:
        chosen = next((r for r in eligible if r["owner_id"] == uid and (r["api_key"] or "").strip()), None)
    if chosen is None:
        chosen = next((r for r in eligible if (r["api_key"] or "").strip()), None)
    if chosen is None and eligible:
        chosen = eligible[0]

    if chosen is not None:
        return {
            "ai_mode": ai_mode,
            "api_base_url": chosen["api_base_url"],
            "model": chosen["model"],
            "api_key": chosen["api_key"],
            "active_model_id": chosen["id"],
        }
    return {
        "ai_mode": ai_mode,
        "api_base_url": kv.get("api_base_url", "https://api.deepseek.com/v1"),
        "model": kv.get("model", "deepseek-chat"),
        "api_key": "",
        "active_model_id": "",
    }


def fetch_hardware_pool(scope: str, user_id: str) -> list[dict[str, Any]]:
    """查询个人或电赛小队队友共享池中的全部器件，并实时计算空闲数量与在用项目。"""
    with db_session() as conn:
        if scope == "mine":
            where_clause = "p.owner_id = ?"
            params: list[Any] = [user_id]
        else:
            # 队友共享硬件池：自己拥有的 + 同队队友公开共享的
            where_clause = """
                (
                    p.owner_id = ?
                    OR (
                        p.shared = 1 AND p.owner_id IN (
                            SELECT tm2.user_id
                            FROM team_members tm1
                            JOIN team_members tm2 ON tm1.team_id = tm2.team_id
                            WHERE tm1.user_id = ?
                        )
                    )
                )
            """
            params = [user_id, user_id]

        rows = conn.execute(
            f"""
            SELECT p.*,
                   g.name AS group_name,
                   u.name AS owner_name
            FROM parts p
            LEFT JOIN groups g ON g.id = p.group_id
            LEFT JOIN users u ON u.id = p.owner_id
            WHERE {where_clause}
            ORDER BY p.updated_at DESC
            """,
            params,
        ).fetchall()

        alloc_rows = conn.execute(
            """
            SELECT b.part_id, b.allocated_qty, pr.name AS project_name
            FROM bom_items b
            JOIN projects pr ON pr.id = b.project_id
            WHERE b.part_id IS NOT NULL AND b.allocated_qty > 0 AND pr.status != 'disassembled'
            """
        ).fetchall()

    in_use_map: dict[str, int] = {}
    proj_map: dict[str, list[str]] = {}
    for ar in alloc_rows:
        pid = ar["part_id"]
        in_use_map[pid] = in_use_map.get(pid, 0) + int(ar["allocated_qty"])
        proj_map.setdefault(pid, [])
        if ar["project_name"] not in proj_map[pid]:
            proj_map[pid].append(ar["project_name"])

    pool: list[dict[str, Any]] = []
    for r in rows:
        qty = int(r["quantity"])
        in_use = in_use_map.get(r["id"], 0)
        avail = max(0, qty - in_use)
        pool.append(
            {
                "id": r["id"],
                "name": r["name"],
                "model": r["model"],
                "lcsc_code": r["lcsc_code"],
                "group_name": r["group_name"] or "未分组",
                "voltage": r["voltage"],
                "package": r["package"],
                "location_note": r["location_note"] or "",
                "owner_id": r["owner_id"],
                "owner_name": r["owner_name"] or "队长",
                "quantity": qty,
                "in_use_qty": in_use,
                "available_qty": avail,
                "active_projects": proj_map.get(r["id"], []),
                "unit_price": float(r["unit_price"]),
                "price_source": r["price_source"] or "",
                "kit_name": r["kit_name"] or "",
                "pinout_notes": r["pinout_notes"],
                "tags": json.loads(r["tags"] or "[]"),
            }
        )
    return pool


# 需求领域关键词 -> 匹配库内器件关键词 + 缺失时建议立创查询词
REQUIREMENT_DOMAINS: list[dict[str, Any]] = [
    {
        "domain": "主控芯片/MCU",
        "goal_kws": ("主控", "单片机", "mcu", "stm32", "mspm0", "esp32", "控制", "小车", "云台", "系统", "pid", "电赛"),
        "part_kws": ("stm32", "mspm0", "esp32", "rp2040", "arduino", "主控"),
        "fallback_missing": ("MSPM0G3507", "电赛主控核心板", 1),
    },
    {
        "domain": "视觉识别模组",
        "goal_kws": ("视觉", "识别", "摄像头", "opencv", "目标", "追踪", "激光", "色块", "矩形", "巡线", "openmv", "k230"),
        "part_kws": ("k230", "openmv", "视觉", "摄像头"),
        "fallback_missing": ("K230-CanMV", "AI视觉识别模块", 1),
    },
    {
        "domain": "姿态/运动传感器",
        "goal_kws": ("陀螺仪", "姿态", "平衡", "imu", "角度", "偏航", "航向", "小车", "自平衡", "云台"),
        "part_kws": ("mpu6050", "imu", "陀螺仪"),
        "fallback_missing": ("MPU6050", "六轴姿态传感器模块", 1),
    },
    {
        "domain": "温度采集传感器",
        "goal_kws": ("温度", "温控", "测温", "加热", "散热", "ntc", "环境"),
        "part_kws": ("ntc", "sht30", "dht", "热敏", "温湿度"),
        "fallback_missing": ("NTC-MF52-10K", "温度采样传感器模块", 1),
    },
    {
        "domain": "测距/避障传感器",
        "goal_kws": ("测距", "避障", "超声波", "激光测距", "跟随", "距离"),
        "part_kws": ("hc-sr04", "vl53l0x", "超声波", "测距"),
        "fallback_missing": ("HC-SR04", "超声波测距模块", 1),
    },
    {
        "domain": "灰度巡线阵列",
        "goal_kws": ("巡线", "循迹", "黑线", "赛道"),
        "part_kws": ("灰度", "巡线", "循迹"),
        "fallback_missing": ("8CH-Grayscale", "八路灰度巡线模块", 1),
    },
    {
        "domain": "直流电机与编码器",
        "goal_kws": ("小车", "底盘", "轮子", "移动", "电机", "编码器", "测速"),
        "part_kws": ("电机", "jgb37", "编码器"),
        "fallback_missing": ("JGB37-520", "编码器直流减速电机", 2),
    },
    {
        "domain": "电机驱动器",
        "goal_kws": ("小车", "电机", "风扇", "驱动", "正反转", "tb6612", "调速"),
        "part_kws": ("tb6612", "l298", "drv", "驱动"),
        "fallback_missing": ("TB6612FNG", "双路直流电机驱动模块", 1),
    },
    {
        "domain": "二自由度云台/舵机",
        "goal_kws": ("云台", "舵机", "打靶", "激光追踪", "云台追踪"),
        "part_kws": ("舵机", "云台", "mg996", "sg90"),
        "fallback_missing": ("2DOF-Gimbal-Laser", "二自由度舵机云台套件", 1),
    },
    {
        "domain": "屏幕显示交互",
        "goal_kws": ("显示", "屏幕", "oled", "tft", "界面", "波形", "状态", "小车", "温控", "电赛"),
        "part_kws": ("oled", "ssd1306", "st7789", "tft", "屏幕"),
        "fallback_missing": ("SSD1306", "0.96寸 OLED 显示屏", 1),
    },
    {
        "domain": "电源稳压降压",
        "goal_kws": ("电源", "供电", "降压", "稳压", "电池", "小车", "电机", "电赛"),
        "part_kws": ("lm2596", "ams1117", "xl4015", "稳压", "降压"),
        "fallback_missing": ("LM2596S", "DC-DC可调降压模块", 1),
    },
    {
        "domain": "声光报警提示",
        "goal_kws": ("报警", "蜂鸣器", "提示", "声光", "超温", "预警"),
        "part_kws": ("蜂鸣器", "buzzer"),
        "fallback_missing": ("Buzzer-3.3V-Low", "有源蜂鸣器声光报警模块", 1),
    },
]


def _part_text(p: dict[str, Any]) -> str:
    return f"{p['name']} {p['model']} {p['group_name']} {' '.join(p['tags'])} {p['pinout_notes']}".lower()


def _offline_review(goal: str, pool: list[dict[str, Any]], user_id: str = "usr_me") -> dict[str, Any]:
    g_low = goal.lower()
    matched_domains = [d for d in REQUIREMENT_DOMAINS if any(kw in g_low for kw in d["goal_kws"])]
    if not matched_domains:
        # 通用嵌入式项目默认审查 主控 + 显示 + 电源
        matched_domains = [REQUIREMENT_DOMAINS[0], REQUIREMENT_DOMAINS[9], REQUIREMENT_DOMAINS[10]]

    reusable_parts: list[dict[str, Any]] = []
    warnings: list[str] = []
    missing_parts: list[dict[str, Any]] = []
    seen_part_ids: set[str] = set()

    for dom in matched_domains:
        candidates = [p for p in pool if any(pk in _part_text(p) for pk in dom["part_kws"])]
        if candidates:
            # 优先选当前空闲可用、且属于当前用户的器件
            candidates.sort(key=lambda p: (1 if p["available_qty"] > 0 else 0, 1 if p["owner_id"] == user_id else 0, p["available_qty"]), reverse=True)
            best = candidates[0]
            if best["id"] in seen_part_ids:
                continue
            seen_part_ids.add(best["id"])

            if best["available_qty"] > 0:
                status_text = "空闲可直接复用"
            else:
                proj_str = "、".join(best["active_projects"]) or "其他项目"
                status_text = f"已被「{proj_str}」占用，需先拆机归库"
                warnings.append(f"「{best['name']}」当前空闲为 0（被 {proj_str} 占用），建议先拆机释放即可复用，无需重买。")

            if best["owner_id"] != user_id:
                status_text += f"（来自队友 {best['owner_name']} 共享）"

            reusable_parts.append(
                {
                    "part_id": best["id"],
                    "part_name": best["name"],
                    "model": best["model"],
                    "lcsc_code": best["lcsc_code"],
                    "owner_name": best["owner_name"],
                    "location_note": best["location_note"],
                    "available_qty": best["available_qty"],
                    "required_qty": dom["fallback_missing"][2],
                    "reuse_status": status_text,
                    "role": dom["domain"],
                    "unit_price": best["unit_price"],
                }
            )
        else:
            q_kw, desc, req_qty = dom["fallback_missing"]
            lcsc_res = lookup_lcsc_price(q_kw, try_online=False)
            hit = lcsc_res["matches"][0] if lcsc_res["matches"] else None
            missing_parts.append(
                {
                    "part_name": hit["name"] if hit else desc,
                    "model_spec": hit["model"] if hit else q_kw,
                    "lcsc_code": hit["lcsc_code"] if hit else "",
                    "required_qty": req_qty,
                    "estimated_price": hit["unit_price"] if hit else 10.0,
                    "reason": f"目标需要「{dom['domain']}」，当前可用池未检索到匹配器件",
                    "lcsc_url": hit["lcsc_url"] if hit else lcsc_res["lcsc_search_url"],
                }
            )

    est_cost = round(sum(m["required_qty"] * m["estimated_price"] for m in missing_parts), 2)
    clean_title = re.sub(r"[，。！？,.!?]+.*$", "", goal.strip())[:24] or "新硬件复用项目"

    return {
        "provider": "offline-hardware-advisor",
        "model": "partbox-local-v2",
        "suggested_project_name": clean_title,
        "summary": (
            f"共检索 {len(pool)} 种硬件资产：可复用 {len(reusable_parts)} 种器件，"
            f"待补采购 {len(missing_parts)} 种（立创参考缺口预算 ¥{est_cost:.2f}）。"
        ),
        "reusable_parts": reusable_parts,
        "warnings": warnings,
        "missing_parts": missing_parts,
        "estimated_missing_cost": est_cost,
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }


def _offline_inspirations(preference: str, pool: list[dict[str, Any]]) -> dict[str, Any]:
    def find_part(*kws: str) -> dict[str, Any] | None:
        hits = [p for p in pool if any(k in _part_text(p) for k in kws)]
        hits.sort(key=lambda p: p["available_qty"], reverse=True)
        return hits[0] if hits else None

    stm32 = find_part("stm32", "mspm0", "esp32")
    mspm0 = find_part("mspm0")
    oled = find_part("oled", "ssd1306")
    k230 = find_part("k230", "openmv")
    mpu = find_part("mpu6050", "陀螺仪")
    tb6612 = find_part("tb6612", "电机驱动")
    motor = find_part("jgb37", "电机")
    ntc = find_part("ntc", "热敏")
    lm2596 = find_part("lm2596", "降压")

    ideas: list[dict[str, Any]] = []

    # 灵感 1：围绕主控 + 视觉 + 电机 + 陀螺仪（电赛控制/小车方向）
    car_parts = [p for p in (mspm0 or stm32, k230, mpu, tb6612, motor, lm2596, oled) if p is not None]
    if len(car_parts) >= 3:
        missing_car = []
        if not find_part("灰度", "巡线"):
            lc = lookup_lcsc_price("8CH-Grayscale", try_online=False)["matches"]
            m_info = lc[0] if lc else {"name": "八路灰度巡线模块", "model": "8CH-Grayscale", "lcsc_code": "C883104", "unit_price": 19.0}
            missing_car.append({"part_name": m_info["name"], "model_spec": m_info["model"], "lcsc_code": m_info["lcsc_code"], "required_qty": 1, "estimated_price": m_info["unit_price"], "reason": "用于黑线路径闭环追踪"})
        ideas.append(
            {
                "title": "电赛自动寻迹与视觉协同小车原型",
                "difficulty": "进阶 · 电赛热身",
                "pitch": "零重复购买主控和驱动！复用你和队友的 MSPM0/STM32 + K230 视觉 + MPU6050 航向闭环 + 编码器电机。",
                "reused_parts": [{"part_id": p["id"], "part_name": p["name"], "model": p["model"], "owner_name": p["owner_name"], "available_qty": p["available_qty"], "unit_price": p["unit_price"]} for p in car_parts],
                "missing_parts": missing_car,
                "extra_cost": round(sum(m["required_qty"] * m["estimated_price"] for m in missing_car), 2),
                "highlights": ["团队三人分工天然契合（控制/视觉/电源）", "可直接跑通编码器PID速度环与UART视觉通讯"],
            }
        )

    # 灵感 2：围绕视觉 + 陀螺仪 + OLED 的零成本/极低成本桌面视觉靶标追踪装置
    if k230 or stm32:
        vis_parts = [p for p in (stm32 or mspm0, k230, mpu, oled) if p is not None]
        lc_g = lookup_lcsc_price("2DOF-Gimbal-Laser", try_online=False)["matches"]
        g_info = lc_g[0] if lc_g else {"name": "二自由度舵机云台套件", "model": "2DOF-Gimbal-Laser", "lcsc_code": "C510299", "unit_price": 29.0}
        ideas.append(
            {
                "title": "桌面视觉矩形识别与激光云台追踪节点",
                "difficulty": "中等 · 电赛控制题高频",
                "pitch": "复用林同学的 K230 视觉模块与现有主控/OLED，仅补一套舵机云台即可演练电赛经典视觉追踪题。",
                "reused_parts": [{"part_id": p["id"], "part_name": p["name"], "model": p["model"], "owner_name": p["owner_name"], "available_qty": p["available_qty"], "unit_price": p["unit_price"]} for p in vis_parts],
                "missing_parts": [{"part_name": g_info["name"], "model_spec": g_info["model"], "lcsc_code": g_info["lcsc_code"], "required_qty": 1, "estimated_price": g_info["unit_price"], "reason": "二自由度云台执行机构"}],
                "extra_cost": round(float(g_info["unit_price"]), 2),
                "highlights": ["K230 串口下发目标偏差 dx/dy", "主控跑增量式 PID 控制双轴舵机"],
            }
        )

    # 灵感 3：完全零新增成本（¥0）利用现有空闲硬件立刻可搭
    zero_parts = [p for p in (mspm0 or stm32, ntc, oled, lm2596, mpu) if p is not None and p["available_qty"] > 0]
    if not zero_parts:
        zero_parts = [p for p in pool if p["available_qty"] > 0][:4]
    if zero_parts:
        ideas.append(
            {
                "title": "¥0 零成本桌面便携多功能环境与姿态仪",
                "difficulty": "轻量 · 今晚就能跑通",
                "pitch": f"完全使用当前空闲的 {len(zero_parts)} 件库内硬件，无需下单等待快递，直接上电验证。",
                "reused_parts": [{"part_id": p["id"], "part_name": p["name"], "model": p["model"], "owner_name": p["owner_name"], "available_qty": p["available_qty"], "unit_price": p["unit_price"]} for p in zero_parts],
                "missing_parts": [],
                "extra_cost": 0.0,
                "highlights": ["全部器件当前空闲可用", "适合做软件工程大作业/嵌入式模板快速演示"],
            }
        )

    pref_note = f"（已结合偏好「{preference.strip()}」排序）" if preference.strip() else ""
    return {
        "provider": "offline-hardware-advisor",
        "model": "partbox-local-v2",
        "summary": f"基于当前资产池 {len(pool)} 种器件，为你组合出 {len(ideas)} 个高复用项目方案{pref_note}：",
        "ideas": ideas,
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }


def _extract_json(raw: str) -> dict[str, Any]:
    s = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, re.DOTALL)
    if fence:
        s = fence.group(1)
    else:
        brace = re.search(r"(\{.*\})", s, re.DOTALL)
        if brace:
            s = brace.group(1)
    return json.loads(s)


async def _call_online_llm(system_prompt: str, user_payload: dict[str, Any], settings: dict[str, str]) -> tuple[dict[str, Any], int, int]:
    base_url = settings["api_base_url"].rstrip("/")
    model = settings.get("model") or "deepseek-chat"
    api_key = settings["api_key"]
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.35,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
            },
        )
        resp.raise_for_status()
        data = resp.json()
    parsed = _extract_json(data["choices"][0]["message"]["content"])
    usage = data.get("usage") or {}
    return parsed, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)


def _record_ai_log(
    mode: str,
    provider: str,
    model: str,
    scope: str,
    summary: str,
    pt: int,
    ct: int,
    owner_id: str | None = None,
) -> str:
    lid = new_id("ai")
    eff_owner = owner_id or CURRENT_USER_ID.get() or "usr_me"
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO ai_logs (id, mode, provider, model, scope, prompt_summary, prompt_tokens, completion_tokens, adopted, owner_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (lid, mode, provider, model, scope, summary[:300], pt, ct, eff_owner, utc_now()),
        )
    return lid


_CONSUMABLE_KEYWORDS = (
    "杜邦线", "面包板", "洞洞板", "万能板", "排针", "排母", "跳线帽", "连接线", "导线",
    "usb线", "数据线", "type-c线", "铜柱", "尼龙柱", "螺丝", "螺母", "亚克力", "底板",
    "安装板", "支架", "扎带", "胶带", "热熔胶", "焊锡", "松香", "热缩管", "接线端子",
    "鳄鱼夹", "直插电阻", "贴片电阻", "电阻包", "电容包", "电阻电容", "dupont", "jumper wire",
    "breadboard", "standoff", "screw", "acrylic",
)


def _is_consumable_item(part_name: str, model_spec: str = "") -> bool:
    hay = f"{part_name or ''} {model_spec or ''}".lower()
    return any(kw in hay for kw in _CONSUMABLE_KEYWORDS)


def _filter_non_consumable_missing(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        m for m in (items or [])
        if isinstance(m, dict) and not _is_consumable_item(str(m.get("part_name") or ""), str(m.get("model_spec") or ""))
    ]


_NO_CONSUMABLES_PROMPT_RULE = (
    "【重要排除规则】严禁在 missing_parts 中列出或统计实验室常规耗材、线材与机械安装辅料"
    "（包括但不限于：杜邦线、面包板、洞洞板、排针/排母、跳线帽、USB数据线/导线、铜柱、螺丝/螺母、亚克力底板/安装底板、扎带、胶带、焊锡、热缩管、普通电阻/电容包等）；"
    "仅统计真正需要采购的核心功能硬件模块（主控板、传感器模块、电机/舵机/驱动板、显示屏、通信模块、电源管理模块、视觉/算力板、专用芯片等）。"
)


async def review_project_hardware(goal: str, scope: str, user_id: str) -> dict[str, Any]:
    pool = fetch_hardware_pool(scope, user_id)
    settings = load_user_ai_config(user_id)
    use_online = settings.get("ai_mode", "auto") != "offline" and bool(settings.get("api_key", "").strip())

    result: dict[str, Any]
    if use_online:
        sys_prompt = (
            "你是电子设计竞赛硬件顾问。请审查用户想做的项目，在给定 hardware_pool 中最大化复用已有/队友硬件，区分空闲可用与已被项目占用，"
            "列出真正缺少的核心功能硬件（尽量给出常见型号和人民币参考单价）。"
            + _NO_CONSUMABLES_PROMPT_RULE
            + "严格返回 JSON："
            '{"suggested_project_name":"项目名","summary":"总结","reusable_parts":[{"part_id":"库中id","part_name":"名称","model":"型号","owner_name":"物主","location_note":"存放位置","available_qty":1,"required_qty":1,"reuse_status":"状态说明","role":"承担职责","unit_price":0}],"warnings":["冲突提醒"],"missing_parts":[{"part_name":"缺少的器件","model_spec":"型号","lcsc_code":"","required_qty":1,"estimated_price":10.0,"reason":"原因"}]}'
        )
        try:
            parsed, pt, ct = await _call_online_llm(sys_prompt, {"project_goal": goal, "hardware_pool": pool}, settings)
            missing = _filter_non_consumable_missing(parsed.get("missing_parts") or [])
            for m in missing:
                if not m.get("lcsc_code") or not m.get("estimated_price"):
                    lc = lookup_lcsc_price(m.get("model_spec") or m.get("part_name", ""), try_online=False)
                    if lc["matches"]:
                        m.setdefault("lcsc_code", lc["matches"][0]["lcsc_code"])
                        if not m.get("estimated_price"):
                            m["estimated_price"] = lc["matches"][0]["unit_price"]
                    m["lcsc_url"] = lc["lcsc_search_url"]
                else:
                    m["lcsc_url"] = lookup_lcsc_price(m["lcsc_code"], try_online=False)["lcsc_search_url"]
            est = round(sum(float(m.get("required_qty", 1)) * float(m.get("estimated_price", 0)) for m in missing), 2)
            result = {
                "provider": "openai-compatible",
                "model": settings.get("model", "deepseek-chat"),
                "suggested_project_name": parsed.get("suggested_project_name") or goal[:24],
                "summary": parsed.get("summary") or "已完成在线硬件复用审查。",
                "reusable_parts": parsed.get("reusable_parts") or [],
                "warnings": parsed.get("warnings") or [],
                "missing_parts": missing,
                "estimated_missing_cost": est,
                "prompt_tokens": pt,
                "completion_tokens": ct,
            }
        except Exception as exc:
            result = _offline_review(goal, pool, user_id)
            result["summary"] = f"[在线模型降级至本地引擎: {type(exc).__name__}] " + result["summary"]
    else:
        result = _offline_review(goal, pool, user_id)

    log_id = _record_ai_log("review", result["provider"], result["model"], scope, goal, result["prompt_tokens"], result["completion_tokens"], owner_id=user_id)
    result["log_id"] = log_id
    return result


async def generate_hardware_inspirations(preference: str, scope: str, user_id: str) -> dict[str, Any]:
    pool = fetch_hardware_pool(scope, user_id)
    settings = load_user_ai_config(user_id)
    use_online = settings.get("ai_mode", "auto") != "offline" and bool(settings.get("api_key", "").strip())

    result: dict[str, Any]
    if use_online:
        sys_prompt = (
            "你是电赛与开源硬件创意导师。请基于给定的 hardware_pool 提出 3 个实用且高复用率的硬件项目灵感（优先零成本或低补货成本）。"
            + _NO_CONSUMABLES_PROMPT_RULE
            + "严格返回 JSON："
            '{"summary":"总体建议","ideas":[{"title":"方案名","difficulty":"难度标签","pitch":"一句话亮点","reused_parts":[{"part_id":"库中id","part_name":"名称","model":"型号","owner_name":"物主","available_qty":1,"unit_price":0}],"missing_parts":[{"part_name":"缺少器件","model_spec":"型号","lcsc_code":"","required_qty":1,"estimated_price":10,"reason":"用途"}],"extra_cost":10.0,"highlights":["亮点1","亮点2"]}]}'
        )
        try:
            parsed, pt, ct = await _call_online_llm(sys_prompt, {"preference": preference, "hardware_pool": pool}, settings)
            ideas = parsed.get("ideas") or []
            for idea in ideas:
                if isinstance(idea, dict):
                    filtered_missing = _filter_non_consumable_missing(idea.get("missing_parts") or [])
                    idea["missing_parts"] = filtered_missing
                    idea["extra_cost"] = round(
                        sum(float(m.get("required_qty", 1)) * float(m.get("estimated_price", 0)) for m in filtered_missing),
                        2,
                    )
            result = {
                "provider": "openai-compatible",
                "model": settings.get("model", "deepseek-chat"),
                "summary": parsed.get("summary") or "已为你生成 3 个硬件项目灵感：",
                "ideas": ideas,
                "prompt_tokens": pt,
                "completion_tokens": ct,
            }
        except Exception as exc:
            result = _offline_inspirations(preference, pool)
            result["summary"] = f"[在线模型降级至本地引擎: {type(exc).__name__}] " + result["summary"]
    else:
        result = _offline_inspirations(preference, pool)

    log_id = _record_ai_log("inspire", result["provider"], result["model"], scope, preference or "通用灵感生成", result["prompt_tokens"], result["completion_tokens"], owner_id=user_id)
    result["log_id"] = log_id
    return result
