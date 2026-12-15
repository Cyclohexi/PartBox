<div align="center">

# PartBox

**面向个人嵌入式开发者与电赛小队的轻量级硬件复用资产池、PDF 手册库与 AI MCP 工作台**

[简体中文](./README.md) · [English](./README_EN.md)

[![Version](https://img.shields.io/badge/version-v3.4.0-2563EB?style=flat-square)](https://github.com/Cyclohexi/PartBox/releases)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-OpenAPI%203.1-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![MCP](https://img.shields.io/badge/MCP-JSON--RPC%202.0-7C3AED?style=flat-square)](https://modelcontextprotocol.io/)
[![Docker](https://img.shields.io/badge/Docker-Compose%20Ready-2496ED?style=flat-square&logo=docker&logoColor=white)](#-docker-compose-一键部署推荐)
[![Tests](https://img.shields.io/badge/Pytest-17%2F17%20Passing-16A34A?style=flat-square)](#-自动化测试)
[![Built with Google Antigravity](https://img.shields.io/badge/Built%20with-Google%20Antigravity-4285F4?style=flat-square&logo=google&logoColor=white)](https://github.com/google-antigravity)
[![License](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](./LICENSE)

<br />

<img src="./assets/demo_preview.gif" alt="PartBox v3.4 Demo Preview" width="880" />

</div>

---

## 为什么做 PartBox？

做嵌入式开发和电赛备赛时，最头疼的往往不是写代码，而是**“明明买过一块 STM32 / MPU6050 / TB6612，却想不起在谁手里、有没有被上一个项目占着、数据手册放在哪一层嵌套文件夹里”**。

| 常见痛点 | 传统表格 / 网盘文件夹 | PartBox v3.4 |
| :--- | :--- | :--- |
| **硬件复用状态** | 只记购买总数，不知道哪些拆下来还能用 | **可复用生命周期**：入库 → BOM 一键装配占用（不扣总库存）→ 完结一键拆机归库 |
| **开发板套装管理** | 几十个模块平铺刷屏，套装总价难以核算 | **按套装折叠汇总**、自定义分组拖拽排序、新建套装按单价权重分摊总价 |
| **PDF 手册与原理图** | 微信传文件过期、手机端点开被下载拦截空白 | **自托管 PDF.js v4.8.69 + 中文 CMap**，画布直出原理图，桌面/移动端无缝预览 |
| **AI 写代码协同** | 每次都要手动复制一长串硬件清单给大模型 | **原生 MCP Server**：让 Cursor / Claude / Antigravity 直接读库存、扫本地资料夹上云 |
| **多人小队协作** | 数据混在一起或必须公网 SaaS 付费 | **邀请码组队共享 + 跨队隔离**，单文件 SQLite + Docker 5 秒自托管 |

---

## 界面与核心场景预览

<table>
  <tr>
    <td width="50%">
      <img src="./assets/preview_assemble.png" alt="项目 BOM 一键装配与拆机复用" />
      <p align="center"><b>项目 BOM 一键装配 & 拆机归库</b><br />锁定空闲硬件不扣减总库存，项目结题一键释放复用</p>
    </td>
    <td width="50%">
      <img src="./assets/preview_pdfjs.png" alt="自托管 PDF.js 原理图预览" />
      <p align="center"><b>自托管 PDF.js 手册中心</b><br />内置中文 CMap 画布渲染，彻底绕过浏览器下载拦截</p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="./assets/preview_mcp.png" alt="MCP 扫描本地开发板资料夹入库" />
      <p align="center"><b>MCP 本地资料夹扫描上云</b><br />AI Agent 自动识别模块/套装/原理图并引导确认推送</p>
    </td>
    <td width="50%">
      <img src="./assets/preview_openapi.png" alt="OpenAPI 3.1 自动接口文档" />
      <p align="center"><b>OpenAPI 3.1 实时接口文档</b><br />内置 74 个强类型 RESTful API 与 17 项端到端回归测试</p>
    </td>
  </tr>
</table>

---

## 核心特性一览

- **硬件可复用资产池**：区分「总库存 / 装配占用 / 空闲可复用」，支持「仅看我的 / 队友共享池」双视角统计与按套装折叠。
- **自托管 PDF.js 手册知识库**：支持 PDF / PNG / JPG / MD / TXT 多文件上传；物主可增删，同队成员只读预览与下载；彻底零外链 CDN 依赖。
- **AI 硬件复用顾问**：兼容 DeepSeek、通义千问、Kimi、Gemini、Ollama 等任意 OpenAI 兼容接口；支持队内脱敏共享 Key、项目 BOM 复用审查（自动过滤杜邦线等耗材）与「现有硬件灵感生成」一键转 BOM。
- **双核心 MCP Server（JSON-RPC 2.0 over stdio）**：
  - `read_hardware_inventory`：让写代码的 AI Agent 实时查询小队空闲硬件、引脚备注与 PDF 手册。
  - `ingest_hardware_to_vps`：扫描本地开发板资料夹（如野火 / 江协等），支持跨套装严格隔离与 `manuals_only` 仅补传手册模式。
- **多租户隔离 & 免注册访客沙盒**：支持独立账号注册、邀请码加入小队、免注册临时体验沙盒（退出自动回收），以及管理员多视角调试切换。
- **备忘录全局撤回（`Ctrl+Z`）**：基于 SQLite 事务快照 + 物理手册目录同步恢复，误删硬件、套装或手册均可一键回滚。
- **桌面端 & 移动端自适应**：零前端构建依赖（原生 ES Modules + 内联单色 SVG 图标集），手机端自动切换为四行信息卡片直达手册与编辑。

---

## 快速启动

### 方式一：Docker Compose 一键部署（推荐）

```bash
git clone https://github.com/Cyclohexi/PartBox.git
cd PartBox
docker compose up -d --build
```

启动后浏览器访问 `http://localhost:8000`（OpenAPI 文档位于 `http://localhost:8000/docs`）。所有 SQLite 数据与上传的 PDF 手册会自动持久化在 `./data` 目录。

> 生产环境部署请务必修改默认管理员密码：
> ```bash
> PARTBOX_ADMIN_PASSWORD=your_strong_password docker compose up -d --build
> ```

### 方式二：Python 本地运行

需要 Python 3.11+：

```bash
git clone https://github.com/Cyclohexi/PartBox.git
cd PartBox
pip install -r requirements.txt
python run.py --open
```

- 局域网/公网监听：`python run.py --host 0.0.0.0 --port 8000`
- Windows 用户可直接双击根目录 `一键启动PartBox.bat`。

---

## MCP 客户端接入（Cursor / Claude Desktop / Antigravity）

登录 PartBox Web 端后，点击顶栏 **`AI & MCP` → `MCP 接入与调试`**，即可一键复制自动填充当前账号与站点地址的配置；也可手动写入客户端的 `mcp_config.json`：

```json
{
  "mcpServers": {
    "partbox": {
      "command": "python",
      "args": ["/absolute/path/to/PartBox/mcp_server.py"],
      "env": {
        "PARTBOX_REMOTE_URL": "http://127.0.0.1:8000",
        "PARTBOX_USERNAME": "your_username",
        "PARTBOX_PASSWORD": "your_password"
      }
    }
  }
}
```

配置完成后，直接在对话中对 AI 说：
- *“调用 PartBox 看看我现在有哪些空闲的传感器和主控，帮我设计一个低成本电赛练题方案”*
- *“扫描我本地的 `STM32开发板资料` 文件夹，整理硬件和手册清单并推送到 PartBox”*

---

## 环境变量说明

| 环境变量 | 作用 | 默认值 |
| :--- | :--- | :--- |
| `PARTBOX_ADMIN_PASSWORD` | 首次初始化 `root` 管理员账号的默认密码（生产部署强烈建议修改） | `admin123` |
| `PARTBOX_PORT` | Docker Compose 对外映射端口 | `8000` |
| `PARTBOX_REMOTE_URL` | `mcp_server.py` 连接的目标 PartBox 服务地址 | `http://127.0.0.1:8000` |
| `PARTBOX_USERNAME` | MCP 自动鉴权登录用户名 | — |
| `PARTBOX_PASSWORD` | MCP 自动鉴权登录密码 | — |

---

## 目录结构

```text
PartBox/
├── backend/
│   ├── main.py              # FastAPI 应用入口、静态托管与 MIME 注册
│   ├── db.py                # SQLite Schema、事务快照与初始化迁移
│   ├── schemas.py           # Pydantic v2 强类型请求/响应契约
│   ├── folder_scanner.py    # 本地开发板资料夹解析与套装隔离推送引擎
│   └── routes/              # 模块化路由（auth / parts / projects / ai / import / team / admin）
├── frontend/
│   ├── index.html           # 单页应用骨架
│   ├── css/style.css        # 桌面端 + ≤768px 移动端自适应样式
│   ├── js/                  # 零构建 ES Modules 前端逻辑（api / state / modals / tour / pdf_viewer）
│   └── vendor/pdfjs/        # 自托管 PDF.js v4.8.69 + 中文 CMap 资源
├── tests/                   # 17 项端到端自动化回归测试
├── mcp_server.py            # 标准 JSON-RPC 2.0 MCP Server (stdio)
├── run.py                   # Uvicorn 启动器（自动端口探活 + 局域网提示）
├── Dockerfile               # 轻量容器镜像构建文件
└── docker-compose.yml       # 一键自托管编排配置
```

---

## 自动化测试

```bash
python -m pytest -v
```

覆盖多租户数据隔离、BOM 装配与拆机回滚、跨套装合并隔离、`manuals_only` 补传、备忘录 `Ctrl+Z` 恢复与 MCP 核心流程（17/17 全部通过）。

---

## 致谢

本项目由作者主导产品需求、交互设计与工程决策，并与 **[Google Antigravity](https://github.com/google-antigravity)** 协作完成前后端迭代、MCP 协议集成、自动化测试与部署配置。

---

## 开源协议

本项目基于 [MIT License](./LICENSE) 开源，欢迎 Fork、提 Issue 或 PR！如果 PartBox 帮你的实验室或电赛小队省下了重复采购的冤枉钱，欢迎点一个 Star 支持一下。
