"""多平台硬件参考价格适配器（立创商城 / 立创开发板 / 正点原子 / 野火电子 / 开源平台）。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx

USD_TO_CNY = 7.25

STOP_TOKENS = {
    "模块", "开发板", "核心板", "传感器", "驱动", "驱动板", "电源", "芯片",
    "调试器", "最小系统板", "电赛", "套件", "控制器", "主板", "测试", "未知",
    "我的", "通用", "一个", "硬件",
    "module", "board", "sensor", "driver", "power", "kit", "ic", "mini",
}

# 主流嵌入式与电赛硬件参考目录（覆盖立创商城/立创开发板、正点原子、野火电子及常见开源模块）
LCSC_CATALOG: list[dict[str, Any]] = [
    # --- 立创开发板 (LCKFB) & 立创商城核心芯片 ---
    {"vendor": "立创商城", "lcsc_code": "C8734", "name": "STM32F103C8T6 微控制器/最小系统板", "model": "STM32F103C8T6", "package": "LQFP-48", "voltage": "3.3V", "unit_price": 9.8, "unit": "块", "suggested_group": "主控与开发板"},
    {"vendor": "立创开发板", "lcsc_code": "C42378531", "name": "立创·天猛星 MSPM0G3507 开发板", "model": "LCKFB-TMX-MSPM0G3507", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 49.9, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["天猛星", "立创天猛星", "天猛星开发板", "天猛星MSPM0G3507", "TMX", "LCKFB-TMX", "MSPM0G3507开发板"]},
    {"vendor": "立创开发板", "lcsc_code": "C22751549", "name": "立创·地猛星 MSPM0G3507 开发板", "model": "LCKFB-DMX-MSPM0G3507", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 39.9, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["地猛星", "立创地猛星", "地猛星开发板", "地猛星MSPM0G3507", "DMX", "LCKFB-DMX"]},
    {"vendor": "立创开发板", "lcsc_code": "C41430228", "name": "立创·实战派 ESP32-S3 开发板", "model": "LCKFB-SZPI-ESP32-S3-VA", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 139.0, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["实战派", "立创实战派", "实战派ESP32S3", "实战派ESP32-S3", "SZPI-ESP32-S3"]},
    {"vendor": "立创开发板", "lcsc_code": "C22371244", "name": "立创·实战派 ESP32-C3 开发板", "model": "LCKFB-SZPI-ESP32-C3-VA", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 119.0, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["实战派ESP32C3", "实战派ESP32-C3", "SZPI-ESP32-C3"]},
    {"vendor": "立创商城", "lcsc_code": "C22362630", "name": "TI MSPM0G3507SPTR 微控制器裸芯片", "model": "MSPM0G3507SPTR", "package": "LQFP-48", "voltage": "3.3V", "unit_price": 10.51, "unit": "片", "suggested_group": "主控与开发板", "aliases": ["MSPM0G3507芯片", "MSPM0G3507裸芯片"]},
    {"vendor": "立创商城", "lcsc_code": "C2913202", "name": "ESP32-S3-WROOM-1-N16R8 WiFi/BLE 模组", "model": "ESP32-S3-WROOM-1-N16R8", "package": "模块", "voltage": "3.3V", "unit_price": 24.5, "unit": "块", "suggested_group": "主控与开发板"},
    {"vendor": "立创商城", "lcsc_code": "C2040", "name": "RP2040 双核微控制器芯片/核心板", "model": "RP2040", "package": "QFN-56", "voltage": "3.3V", "unit_price": 8.0, "unit": "块", "suggested_group": "主控与开发板"},
    {"vendor": "立创商城", "lcsc_code": "C28730", "name": "STM32F407VET6 高性能 MCU/核心板", "model": "STM32F407VET6", "package": "LQFP-100", "voltage": "3.3V", "unit_price": 34.0, "unit": "块", "suggested_group": "主控与开发板"},

    # --- 正点原子 (ALIENTEK) 主流开发板与调试器 ---
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 M48Z-M3 STM32F103C8T6 最小系统板", "model": "ATK-M48Z-M3-F103C8T6", "package": "核心板", "voltage": "3.3V/5V", "unit_price": 18.0, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["正点原子STM32F103C8T6", "正点原子C8T6", "M48Z-M3", "正点原子最小系统板", "ALIENTEK STM32F103C8T6"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 Nano STM32F103RBT6 开发板", "model": "ATK-NANO-STM32F103", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 98.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["正点原子Nano", "NanoSTM32", "ATK-NANO"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 Mini STM32F103RCT6 开发板", "model": "ATK-MINI-STM32F103", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 128.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["正点原子Mini", "MiniSTM32", "正点Mini", "ALIENTEK Mini", "STM32F103RCT6开发板", "ATK-MiniSTM32"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 精英 STM32F103ZET6 开发板", "model": "ATK-ELITE-STM32F103", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 218.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["正点原子精英", "精英版", "精英开发板", "ALIENTEK 精英", "STM32F103ZET6精英", "ATK-ELITE"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 战舰 V4 STM32F103ZET6 开发板", "model": "ATK-WARSHIP-STM32F103", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 298.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["正点原子战舰", "战舰V4", "战舰开发板", "ALIENTEK 战舰", "ATK-WARSHIP"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 探索者 V3 STM32F407ZGT6 开发板", "model": "ATK-EXPLORER-STM32F407", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 328.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["正点原子探索者", "探索者V3", "探索者开发板", "STM32F407ZGT6探索者", "ATK-EXPLORER"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 阿波罗 STM32H743 / F429 开发板", "model": "ATK-APOLLO-STM32H743", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 458.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["正点原子阿波罗", "阿波罗开发板", "ATK-APOLLO", "STM32H743阿波罗"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 DNESP32S3 开发板", "model": "ATK-DNESP32S3", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 168.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["正点原子ESP32", "正点原子ESP32S3", "DNESP32S3", "ATK-DNESP32S3"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 ATK-MSPM0G3507 最小系统板", "model": "ATK-MSPM0G3507", "package": "核心板", "voltage": "3.3V/5V", "unit_price": 45.0, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["正点原子MSPM0", "正点原子MSPM0G3507", "ATK-MSPM0G3507"]},
    {"vendor": "正点原子", "lcsc_code": "", "name": "正点原子 ATK-HS-DAP 高速仿真调试器", "model": "ATK-HS-DAP", "package": "调试器", "voltage": "3.3V/5V", "unit_price": 79.0, "unit": "个", "suggested_group": "调试工具", "aliases": ["正点原子DAP", "正点原子下载器", "ATK-HS-DAP", "正点原子仿真器"]},

    # --- 野火电子 (EmbedFire) 主流开发板与调试器 ---
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 小智 STM32F103C8T6 核心板（双USB款）", "model": "EBF-XIAOZHI-F103C8T6", "package": "核心板", "voltage": "3.3V/5V", "unit_price": 10.8, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["野火小智", "野火STM32F103C8T6", "野火STM32F103C8", "野火F103C8T6", "小智核心板", "双USB款", "EmbedFire STM32F103C8T6", "STM32F103C8核心板", "野火C8T6"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 STM32F407VET6 核心板", "model": "EBF-F407VET6", "package": "核心板", "voltage": "3.3V/5V", "unit_price": 49.0, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["野火F407", "野火STM32F407", "野火STM32F407VET6", "EmbedFire F407"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 骄阳 STM32F407IGT6 开发板", "model": "EBF-JIAOYANG-F407", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 239.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["野火骄阳", "骄阳开发板", "STM32F407IGT6"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 ESP32-S3 开发板", "model": "EBF-ESP32-S3", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 59.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["野火ESP32", "野火ESP32S3", "野火ESP32-S3"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 指南者 STM32F103VET6 开发板", "model": "EBF-ZHINANZHE-F103", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 179.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["野火指南者", "指南者开发板", "EmbedFire 指南者", "STM32F103VET6指南者", "指南者"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 霸道 V2 STM32F103ZET6 开发板", "model": "EBF-BADAO-F103", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 259.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["野火霸道", "霸道V2", "霸道开发板", "EmbedFire 霸道", "霸道"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 霸天虎 V2 STM32F407ZGT6 开发板", "model": "EBF-BATIANHU-F407", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 299.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["野火霸天虎", "霸天虎V2", "霸天虎开发板", "EmbedFire 霸天虎", "霸天虎"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 挑战者 V2 STM32H743 / F429 开发板", "model": "EBF-TIAOZHANZHE-H743", "package": "开发板", "voltage": "3.3V/5V", "unit_price": 399.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["野火挑战者", "挑战者V2", "挑战者开发板", "EmbedFire 挑战者", "挑战者"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 鲁班猫 LubanCat RK3566/3568 开发板", "model": "EBF-LUBANCAT", "package": "嵌入式主板", "voltage": "5V/12V", "unit_price": 299.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["鲁班猫", "野火鲁班猫", "LubanCat", "RK3566", "RK3568"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 MSPM0G3507 开发板", "model": "EBF-MSPM0G3507", "package": "核心板", "voltage": "3.3V/5V", "unit_price": 42.0, "unit": "块", "suggested_group": "主控与开发板", "aliases": ["野火MSPM0", "野火MSPM0G3507", "EmbedFire MSPM0"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火小智 7天入门 STM32 高级版套件", "model": "EBF-XIAOZHI-PRO-KIT", "package": "入门套件", "voltage": "3.3V/5V", "unit_price": 149.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["野火小智7天入门stm32高级版", "野火小智高级版", "野火小智39件套", "野火7天入门stm32"]},
    {"vendor": "江协科技", "lcsc_code": "", "name": "江协科技 STM32 入门教程配套套件", "model": "JX-STM32-KIT", "package": "入门套件", "voltage": "3.3V/5V", "unit_price": 98.0, "unit": "套", "suggested_group": "主控与开发板", "aliases": ["江协科技stm32", "江科大stm32", "江协stm32配套", "江科大配套硬件", "科协电子stm32"]},
    {"vendor": "野火电子", "lcsc_code": "", "name": "野火 高速 CMSIS-DAP 仿真器", "model": "EBF-CMSIS-DAP", "package": "调试器", "voltage": "3.3V/5V", "unit_price": 49.0, "unit": "个", "suggested_group": "调试工具", "aliases": ["野火DAP", "野火调试器", "野火仿真器", "EBF-DAP"]},

    # --- 常见传感器 / 视觉 / 驱动 / 接插件 / 调试工具 ---
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "NTC 10K B3950 热敏电阻测温模块", "model": "NTC-MF52-10K", "package": "探头模块", "voltage": "3.3V", "unit_price": 2.2, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "立创商城", "lcsc_code": "C24112", "name": "MPU-6050 六轴陀螺仪加速度计芯片/模块", "model": "MPU-6050", "package": "QFN-24", "voltage": "3.3V~5V", "unit_price": 7.8, "unit": "块", "suggested_group": "传感器与视觉"},
    {"vendor": "嘉楠 CanMV", "lcsc_code": "", "name": "CanMV K230 AI 视觉识别模块", "model": "K230-CanMV", "package": "视觉模组", "voltage": "5V", "unit_price": 149.0, "unit": "套", "suggested_group": "传感器与视觉", "aliases": ["K230", "CanMV K230", "立创庐山派K230"]},
    {"vendor": "星瞳 OpenMV", "lcsc_code": "", "name": "OpenMV4 H7 机器视觉模块", "model": "OpenMV4-H7", "package": "视觉模组", "voltage": "5V", "unit_price": 268.0, "unit": "套", "suggested_group": "传感器与视觉", "aliases": ["OpenMV", "OpenMV4", "OpenMV4 H7"]},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "HC-SR04 超声波测距模块", "model": "HC-SR04", "package": "模块", "voltage": "3.3V~5V", "unit_price": 4.8, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "VL53L0X 激光 ToF 测距传感器", "model": "VL53L0X", "package": "LGA-12 模块", "voltage": "3.3V~5V", "unit_price": 9.5, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "八路灰度巡线传感器模块", "model": "8CH-Grayscale", "package": "阵列模块", "voltage": "3.3V~5V", "unit_price": 19.0, "unit": "条", "suggested_group": "传感器与视觉"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "INA226 I2C 电流电压功率采样模块", "model": "INA226AIDGSR", "package": "MSOP-10", "voltage": "3.3V~5V", "unit_price": 6.8, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "立创商城", "lcsc_code": "C37593", "name": "ADS1115 16位四通道 ADC 芯片/模块", "model": "ADS1115IDGSR", "package": "MSOP-10", "voltage": "3.3V~5V", "unit_price": 8.7, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "DHT11 / SHT30 温湿度传感器模块", "model": "SHT30-I2C", "package": "模块", "voltage": "3.3V~5V", "unit_price": 7.5, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "0.96寸 OLED 显示屏 (SSD1306 I2C)", "model": "SSD1306-4Pin-I2C", "package": "4Pin 模块", "voltage": "3.3V~5V", "unit_price": 8.5, "unit": "块", "suggested_group": "显示与交互"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "1.8寸 / 2.0寸 IPS TFT 彩屏 (ST7789 SPI)", "model": "ST7789-IPS", "package": "SPI 模块", "voltage": "3.3V", "unit_price": 14.5, "unit": "块", "suggested_group": "显示与交互"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "有源蜂鸣器声光报警模块", "model": "Buzzer-3.3V-Low", "package": "3Pin 模块", "voltage": "3.3V", "unit_price": 2.4, "unit": "个", "suggested_group": "显示与交互"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "EC11 旋转编码器带按键模块", "model": "EC11-Module", "package": "插件模块", "voltage": "3.3V~5V", "unit_price": 3.8, "unit": "个", "suggested_group": "显示与交互"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "4x4 矩阵按键模块", "model": "Keypad-4x4", "package": "模块", "voltage": "3.3V~5V", "unit_price": 3.5, "unit": "个", "suggested_group": "显示与交互"},
    {"vendor": "立创商城", "lcsc_code": "C88224", "name": "TB6612FNG 双路直流电机驱动芯片/模块", "model": "TB6612FNG", "package": "SSOP-24", "voltage": "VM 4.5~13.5V / 3.3V", "unit_price": 8.2, "unit": "块", "suggested_group": "电机与电源驱动"},
    {"vendor": "立创商城", "lcsc_code": "C347420", "name": "LM2596S 降压稳压芯片/可调模块", "model": "LM2596S-ADJ", "package": "TO-263", "voltage": "4.5~40V", "unit_price": 4.2, "unit": "块", "suggested_group": "电机与电源驱动"},
    {"vendor": "立创商城", "lcsc_code": "C6186", "name": "AMS1117-3.3 线性稳压芯片/模块", "model": "AMS1117-3.3", "package": "SOT-223", "voltage": "4.5~12V -> 3.3V", "unit_price": 1.5, "unit": "个", "suggested_group": "电机与电源驱动"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "XL4015 5A 大功率降压恒流电源模块", "model": "XL4015-5A", "package": "TO-263-5", "voltage": "4~38V", "unit_price": 8.9, "unit": "块", "suggested_group": "电机与电源驱动"},
    {"vendor": "立创商城", "lcsc_code": "C16581", "name": "TP4056 锂电池充电管理芯片/保护板", "model": "TP4056", "package": "ESOP-8", "voltage": "5V -> 4.2V", "unit_price": 1.6, "unit": "块", "suggested_group": "电机与电源驱动"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "JGB37-520 编码器直流减速电机", "model": "JGB37-520-12V", "package": "37mm 电机", "voltage": "12V", "unit_price": 36.0, "unit": "个", "suggested_group": "电机与电源驱动"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "MG996R / SG90 舵机", "model": "MG996R", "package": "标准舵机", "voltage": "5V~6V", "unit_price": 14.0, "unit": "个", "suggested_group": "电机与电源驱动"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "二自由度云台 + 激光头组件", "model": "2DOF-Gimbal-Laser", "package": "云台套件", "voltage": "5V", "unit_price": 29.0, "unit": "套", "suggested_group": "电机与电源驱动"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "TMC2209 / A4988 步进电机驱动模块", "model": "TMC2209", "package": "模块", "voltage": "5.5~29V", "unit_price": 15.5, "unit": "块", "suggested_group": "电机与电源驱动"},
    {"vendor": "立创商城", "lcsc_code": "C17414", "name": "0805 10kΩ ±1% 贴片电阻 (0805W8F1002T5E)", "model": "0805W8F1002T5E", "package": "0805", "voltage": "50V", "unit_price": 0.03, "unit": "颗", "suggested_group": "阻容与接插件"},
    {"vendor": "立创商城", "lcsc_code": "C17513", "name": "0805 1kΩ ±1% 贴片电阻 (0805W8F1001T5E)", "model": "0805W8F1001T5E", "package": "0805", "voltage": "50V", "unit_price": 0.02, "unit": "颗", "suggested_group": "阻容与接插件"},
    {"vendor": "立创商城", "lcsc_code": "C15849", "name": "0805 1uF 滤波贴片电容 (CL10A105KB8NNNC)", "model": "CL10A105KB8NNNC", "package": "0805", "voltage": "50V", "unit_price": 0.06, "unit": "颗", "suggested_group": "阻容与接插件"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "TYPE-C 16P 贴片母座", "model": "TYPE-C-16P", "package": "SMD", "voltage": "5V~20V", "unit_price": 0.3, "unit": "个", "suggested_group": "阻容与接插件"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "XH2.54 弯针/直针接插件套装", "model": "XH2.54-KIT", "package": "2.54mm", "voltage": "250V", "unit_price": 6.0, "unit": "盒", "suggested_group": "阻容与接插件"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "ST-Link V2 SWD 烧录调试器", "model": "ST-LINK/V2-Mini", "package": "U盘调试器", "voltage": "3.3V/5V", "unit_price": 13.5, "unit": "个", "suggested_group": "调试工具"},
    {"vendor": "立创商城", "lcsc_code": "C14267", "name": "CH340G USB转TTL串口芯片/模块", "model": "CH340G", "package": "SOP-16", "voltage": "3.3V/5V", "unit_price": 4.0, "unit": "个", "suggested_group": "调试工具"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "DAPLink CMSIS-DAP 高速仿真器", "model": "CMSIS-DAP", "package": "模块", "voltage": "3.3V", "unit_price": 16.0, "unit": "个", "suggested_group": "调试工具"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "逻辑分析仪 8通道 24MHz", "model": "Saleae-Clone-8CH", "package": "调试工具", "voltage": "3.3V/5V", "unit_price": 26.0, "unit": "台", "suggested_group": "调试工具"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "HC-05 / JDY-31 蓝牙串口透传模块", "model": "JDY-31", "package": "模块", "voltage": "3.3V", "unit_price": 6.2, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "NEO-6M / ATGM336H GPS 北斗定位模块", "model": "ATGM336H", "package": "模块", "voltage": "3.3V~5V", "unit_price": 18.0, "unit": "个", "suggested_group": "传感器与视觉"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "激光笔/红色650nm点状激光发射模组", "model": "Laser-650nm-5V", "package": "铜头模组", "voltage": "3.3V~5V", "unit_price": 3.2, "unit": "个", "suggested_group": "显示与交互"},
    {"vendor": "开源/通用模块", "lcsc_code": "", "name": "AD9833 / AD9959 DDS信号发生模块", "model": "AD9833", "package": "MSOP-10 模块", "voltage": "3.3V~5V", "unit_price": 16.5, "unit": "块", "suggested_group": "主控与开发板"},
]


def build_vendor_links(query: str, preferred_vendor: str = "") -> list[dict[str, str]]:
    """生成立创商城、正点原子、野火电子与立创开源平台的直达搜索链接。"""
    q = (query or "").strip()
    q_low = q.lower()
    kw = quote(q) if q else ""
    atk_q = q if ("正点原子" in q_low or "alientek" in q_low) else f"正点原子 {q}".strip()
    ebf_q = q if ("野火" in q_low or "embedfire" in q_low) else f"野火 {q}".strip()
    links = [
        {
            "vendor": "立创商城",
            "label": "在立创商城网页搜索 ↗",
            "url": f"https://so.szlcsc.com/global.html?k={kw}" if kw else "https://so.szlcsc.com/",
        },
        {
            "vendor": "正点原子",
            "label": "搜正点原子参考价 ↗",
            "url": f"https://s.taobao.com/search?q={quote(atk_q)}" if kw else "https://www.openedv.com/",
        },
        {
            "vendor": "野火电子",
            "label": "搜野火电子参考价 ↗",
            "url": f"https://s.taobao.com/search?q={quote(ebf_q)}" if kw else "https://doc.embedfire.com/",
        },
        {
            "vendor": "立创开源",
            "label": "在立创开源平台搜参考设计 ↗",
            "url": f"https://oshwhub.com/search?wd={kw}" if kw else "https://oshwhub.com/",
        },
    ]
    if preferred_vendor:
        links.sort(key=lambda lk: 0 if lk["vendor"] == preferred_vendor else 1)
    return links


def _try_fetch_online_lcsc(query: str) -> list[dict[str, Any]]:
    """短超时探测立创公开详情接口（需 Cxxxx 编号）；自动换算美元为人民币并附官方 PDF 链接。"""
    q = query.strip()
    m = re.fullmatch(r"C\d{4,9}", q, re.IGNORECASE)
    if not m:
        return []
    code = m.group(0).upper()
    url = f"https://wmsc.lcsc.com/ftps/wm/product/detail?productCode={code}"
    try:
        resp = httpx.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=2.5)
        if resp.status_code != 200:
            return []
        data = resp.json()
        res = data.get("result") if isinstance(data, dict) else None
        if not isinstance(res, dict) or not res.get("productCode"):
            return []
        price_list = res.get("productPriceList") or []
        raw_price = float(price_list[0].get("productPrice", 0.0)) if price_list else 0.0
        currency = str(price_list[0].get("currencySymbol", "$")) if price_list else "$"
        is_usd = currency == "$" or "USD" in currency.upper()
        cny_price = round(raw_price * USD_TO_CNY, 2) if is_usd else round(raw_price, 2)
        model = res.get("productModel") or ""
        name_cn = res.get("productNameZh") or res.get("catalogName") or ""
        display_name = f"{model} ({name_cn})".strip() if (model and name_cn) else (res.get("productName") or model or code)
        return [
            {
                "vendor": "立创商城",
                "lcsc_code": res.get("productCode", code),
                "name": display_name,
                "model": model,
                "package": res.get("encapStandard") or "",
                "voltage": "",
                "unit_price": cny_price,
                "price_usd": round(raw_price, 4) if is_usd else None,
                "unit": "个",
                "suggested_group": "其他",
                "source": "lcsc-online",
                "datasheet_url": res.get("pdfUrl") or "",
                "lcsc_url": f"https://so.szlcsc.com/global.html?k={quote(code)}",
                "oshwhub_url": f"https://oshwhub.com/search?wd={quote(model or code)}",
            }
        ]
    except Exception:
        return []


def _vendor_item_url(vendor: str, lcsc_code: str, model: str, name: str) -> str:
    kw = lcsc_code or model or name
    if vendor == "正点原子":
        return f"https://s.taobao.com/search?q={quote('正点原子 ' + (model or name))}"
    if vendor == "野火电子":
        return f"https://s.taobao.com/search?q={quote('野火 ' + (model or name))}"
    if vendor == "江协科技":
        return f"https://s.taobao.com/search?q={quote('江协科技 ' + (name or model))}"
    return f"https://so.szlcsc.com/global.html?k={quote(kw)}"


def _to_match_entry(item: dict[str, Any]) -> dict[str, Any]:
    lcsc_code = item["lcsc_code"]
    vendor = item.get("vendor") or ("立创商城" if lcsc_code else "开源/通用模块")
    base = {k: v for k, v in item.items() if k != "aliases"}
    return {
        **base,
        "vendor": vendor,
        "source": "lcsc-cn-verified" if lcsc_code else "vendor-reference-catalog",
        "price_usd": None,
        "datasheet_url": "",
        "lcsc_url": _vendor_item_url(vendor, lcsc_code, item["model"], item["name"]),
        "oshwhub_url": f"https://oshwhub.com/search?wd={quote(item['model'] or item['name'])}",
    }


def _enrich_online_meta(entry: dict[str, Any], code: str, try_online: bool) -> None:
    """保留国内参考人民币单价，仅补充官方 PDF 手册链接与美元参考价。"""
    if not (try_online and code):
        return
    live = _try_fetch_online_lcsc(code)
    if live:
        entry["price_usd"] = live[0]["price_usd"]
        entry["datasheet_url"] = live[0]["datasheet_url"]


def lookup_lcsc_price(query: str, try_online: bool = True) -> dict[str, Any]:
    """根据型号、名称、品牌或立创编号(Cxxxx)查询立创、正点原子、野火等多平台参考价格。"""
    q = (query or "").strip()
    if not q:
        return {
            "query": "",
            "matches": [],
            "lcsc_search_url": "https://so.szlcsc.com/",
            "oshwhub_url": "https://oshwhub.com/",
            "vendor_links": build_vendor_links(""),
        }

    lcsc_search_url = f"https://so.szlcsc.com/global.html?k={quote(q)}"
    oshwhub_url = f"https://oshwhub.com/search?wd={quote(q)}"
    vendor_links = build_vendor_links(q)

    if re.fullmatch(r"C\d{4,9}", q, re.IGNORECASE):
        code_upper = q.upper()
        for item in LCSC_CATALOG:
            if item["lcsc_code"].upper() == code_upper:
                entry = _to_match_entry(item)
                _enrich_online_meta(entry, code_upper, try_online)
                return {
                    "query": q,
                    "matches": [entry],
                    "lcsc_search_url": lcsc_search_url,
                    "oshwhub_url": oshwhub_url,
                    "vendor_links": vendor_links,
                }
        online_hits = _try_fetch_online_lcsc(code_upper) if try_online else []
        if online_hits:
            return {
                "query": q,
                "matches": online_hits,
                "lcsc_search_url": lcsc_search_url,
                "oshwhub_url": oshwhub_url,
                "vendor_links": vendor_links,
            }

    q_low = q.lower()
    q_norm = re.sub(r"[\s_\-]+", "", q_low)
    split_tokens = [t for t in re.split(r"[\s_\-/,，·]+", q_low) if len(t) >= 2]
    script_tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{2,}", q_low)
    tokens: list[str] = []
    seen_toks: set[str] = set()
    for tok in [*split_tokens, *script_tokens]:
        if len(tok) >= 2 and tok not in STOP_TOKENS and tok not in seen_toks:
            seen_toks.add(tok)
            tokens.append(tok)

    prefer_atk = any(
        k in q_low
        for k in ("正点原子", "正点", "alientek", "atk-", "atk", "m48z", "战舰", "探索者", "阿波罗", "nano")
    ) or ("精英" in q_low and any(k in q_low for k in ("开发板", "stm32", "正点")))
    prefer_ebf = any(
        k in q_low
        for k in (
            "野火", "embedfire", "ebf-", "ebf", "小智", "骄阳", "指南者", "霸道", "霸天虎", "挑战者", "鲁班猫", "lubancat"
        )
    )
    prefer_jx = any(k in q_low for k in ("江协", "江科大", "科协电子"))
    prefer_lcsc = any(k in q_low for k in ("立创", "lckfb", "天猛星", "地猛星", "实战派"))

    preferred_vendor = ""
    preferred_vendors: set[str] = set()
    if prefer_ebf:
        preferred_vendor = "野火电子"
        preferred_vendors = {"野火电子"}
    elif prefer_atk:
        preferred_vendor = "正点原子"
        preferred_vendors = {"正点原子"}
    elif prefer_jx:
        preferred_vendor = "江协科技"
        preferred_vendors = {"江协科技"}
    elif prefer_lcsc:
        preferred_vendor = "立创开发板" if any(k in q_low for k in ("天猛星", "地猛星", "实战派", "lckfb", "立创开发板")) else "立创商城"
        preferred_vendors = {"立创开发板", "立创商城"}

    vendor_links = build_vendor_links(q, preferred_vendor)

    scored: list[tuple[int, dict[str, Any]]] = []

    for item in LCSC_CATALOG:
        code_low = item["lcsc_code"].lower()
        model_low = item["model"].lower()
        model_norm = re.sub(r"[\s_\-]+", "", model_low)
        name_low = item["name"].lower()
        vendor = item.get("vendor", "")
        hay = f"{code_low} {model_low} {name_low}".strip()
        hay_norm = re.sub(r"[\s_\-]+", "", hay)
        aliases_norm = [re.sub(r"[\s_\-]+", "", a.lower()) for a in (item.get("aliases") or [])]

        score = 0
        if code_low and q_low == code_low:
            score += 100
        elif q_norm == model_norm:
            score += 100
        elif len(q_norm) >= 3 and q_low not in STOP_TOKENS and (q_low in hay or q_norm in hay_norm):
            score += 65

        best_alias_q = 0
        for a_norm in aliases_norm:
            if not a_norm:
                continue
            if q_norm == a_norm:
                best_alias_q = max(best_alias_q, 110)
            elif len(a_norm) >= 2 and a_norm in q_norm:
                best_alias_q = max(best_alias_q, 75)
            elif len(q_norm) >= 2 and q_low not in STOP_TOKENS and q_norm in a_norm:
                best_alias_q = max(best_alias_q, 65)
        score += best_alias_q

        for tok in tokens:
            tok_norm = re.sub(r"[\s_\-]+", "", tok)
            if tok_norm in aliases_norm:
                score += 55
            elif tok in model_low or tok_norm in model_norm or (code_low and tok == code_low):
                score += 30
            elif tok in name_low:
                score += 25 if len(tok) >= 3 else 15

        if score > 0 and preferred_vendors:
            if vendor in preferred_vendors:
                score += 45
            else:
                score -= 45

        if score >= 25:
            if ("开发板" in q_low or "核心板" in q_low) and ("开发板" in name_low or "核心板" in name_low):
                score += 12
            if "芯片" in q_low and "芯片" in name_low:
                score += 12
            if not preferred_vendors and item["lcsc_code"]:
                score += 3
            scored.append((score, item))

    scored.sort(key=lambda x: x[0], reverse=True)
    matches = []
    for idx, (_, item) in enumerate(scored[:6]):
        entry = _to_match_entry(item)
        if idx == 0:
            _enrich_online_meta(entry, item["lcsc_code"], try_online)
        matches.append(entry)

    return {
        "query": q,
        "matches": matches,
        "lcsc_search_url": lcsc_search_url,
        "oshwhub_url": oshwhub_url,
        "vendor_links": vendor_links,
    }
