# PartBox v3.4 — Hardware Reuse Asset Pool & Team Workbench

> 面向个人嵌入式开发者与**三人电赛小队**的轻量级硬件复用资产管理系统，集成 **可复用硬件资产池、自托管 PDF.js 手册知识库、AI 硬件复用顾问、标准 MCP Server** 四大核心能力，适配桌面端与移动端。

## 核心特性

- **硬件可复用生命周期**：持续入库积累 → 项目 BOM 一键装配占用（不扣减总库存）→ 完结后一键拆机归库复用，告别重复采购。
- **套装折叠与自定义拖拽分组**：支持「新建硬件套装」、按参考单价权重/件数自动分摊总价、首页按套装折叠汇总、自定义分组拖拽排序。
- **硬件手册中心（自托管 PDF.js）**：支持多文件上传 PDF / 引脚图 / MD / TXT；物主可上传删除、同队队友只读预览与下载；内置 PDF.js v4.8.69 + 中文 CMap 画布渲染，彻底解决手机浏览器与下载扩展拦截预览空白问题。
- **多租户隔离与免注册访客沙盒**：支持独立账号注册登录、邀请码组队共享、跨队数据隔离、免注册临时访客沙盒（关闭页面自动清理）及管理员调试视角切换。
- **备忘录全局撤回**：支持 `Ctrl+Z` 或顶栏「撤回」一键恢复误删硬件、套装、手册及库存改动（SQLite 快照 + 物理手册同步恢复）。
- **AI 硬件顾问（多模型共享）**：兼容 DeepSeek / 通义千问 / Kimi / Gemini / Ollama 等任意 OpenAI 兼容接口，支持队内脱敏共享（不暴露明文 Key），提供「项目硬件复用审查」（自动过滤杜邦线等耗材）与「现有硬件灵感生成」并一键转项目 BOM。
- **双核心 MCP Server（JSON-RPC 2.0 over stdio）**：
  - `read_hardware_inventory`：供写代码 AI Agent 实时读取可用硬件池与数据手册。
  - `ingest_hardware_to_vps`：扫描本地开发板资料夹，引导确认套装、单价与手册后自动推送至远程服务（内置跨套装隔离与 `manuals_only` 补传模式）。
- **OpenAPI 3.1 实时接口文档**：启动后访问 `/docs` 查看并调试全部 74 个强类型 RESTful API。

## 技术栈

- **后端**：Python 3.11+ · FastAPI · Pydantic v2 · SQLite 3 · Uvicorn
- **前端**：原生 HTML5 / CSS3 / ES Modules JS（零构建依赖）· 内联单色 SVG 图标集 · 自托管 PDF.js v4.8.69
- **智能体协议**：Model Context Protocol (MCP, JSON-RPC 2.0 over stdio)
- **测试**：Pytest + FastAPI TestClient（17 项端到端自动化集成测试）

## 快速启动

```bash
pip install -r requirements.txt
python run.py --open
```

Windows 用户也可直接双击 `一键启动PartBox.bat`。默认监听 `http://127.0.0.1:8000`（支持 `--host 0.0.0.0 --port 8000` 局域网/公网部署）。

### 常用环境变量

| 环境变量 | 说明 | 默认值 |
| :--- | :--- | :--- |
| `PARTBOX_ADMIN_PASSWORD` | 首次初始化 `root` 管理员账号的默认密码（生产部署请务必修改） | `admin123` |
| `PARTBOX_REMOTE_URL` | MCP 客户端连接的远程 PartBox 服务地址 | `http://127.0.0.1:8000` |
| `PARTBOX_USERNAME` / `PARTBOX_PASSWORD` | MCP 工具自动登录推送/读库凭据 | — |

## MCP 客户端接入

```bash
python mcp_server.py
```

登录 Web 端后点击右上角 **`AI & MCP` → `MCP 接入与调试`**，即可一键复制自动匹配当前账号与站点地址的 `mcpServers` JSON 配置。

## 运行自动化测试

```bash
python -m pytest -v
```
