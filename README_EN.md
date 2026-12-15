<div align="center">

# PartBox

**Lightweight Hardware Reuse Asset Pool, Self-Hosted Datasheet Hub & AI MCP Workbench for Embedded Makers & Robotics Teams**

[简体中文](./README.md) · [English](./README_EN.md)

[![Version](https://img.shields.io/badge/version-v3.4.0-2563EB?style=flat-square)](https://github.com/Cyclohexi/PartBox/releases)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-OpenAPI%203.1-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![MCP](https://img.shields.io/badge/MCP-JSON--RPC%202.0-7C3AED?style=flat-square)](https://modelcontextprotocol.io/)
[![Docker](https://img.shields.io/badge/Docker-Compose%20Ready-2496ED?style=flat-square&logo=docker&logoColor=white)](#-quick-start)
[![Tests](https://img.shields.io/badge/Pytest-17%2F17%20Passing-16A34A?style=flat-square)](#-automated-tests)
[![Built with Google Antigravity](https://img.shields.io/badge/Built%20with-Google%20Antigravity-4285F4?style=flat-square&logo=google&logoColor=white)](https://github.com/google-antigravity)
[![License](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](./LICENSE)

<br />

<img src="./assets/demo_preview.gif" alt="PartBox v3.4 Demo Preview" width="880" />

</div>

---

## Why PartBox?

When building embedded projects or preparing for electronics competitions, the biggest time sink is rarely the firmware—it's asking **"Wait, don't we already own an STM32 / MPU6050 / TB6612? Who has it, is it bolted onto an old prototype, and where is its schematic PDF?"**

| Pain Point | Spreadsheets & Shared Folders | PartBox v3.4 |
| :--- | :--- | :--- |
| **Reusable Stock Tracking** | Only tracks purchase counts; no idea what's idle | **Full Reuse Lifecycle**: Stock In → One-Click BOM Reserve (never deducts total stock) → One-Click Disassemble & Return |
| **Dev-Kit Bundles** | Dozens of loose modules clutter the table; hard to track kit cost | **Kit-Level Folding**, drag-and-drop custom groups, and automatic price allocation across kit modules |
| **Datasheets & Schematics** | Broken chat links; mobile browsers force downloads or show blank frames | **Self-Hosted PDF.js v4.8.69 + CJK CMap** canvas rendering—zero CDN dependencies, works on desktop & mobile |
| **AI Coding Context** | Copy-pasting part lists into prompts every session | **Native MCP Server**: Let Cursor / Claude / Antigravity query live inventory and ingest local SDK folders |
| **Small-Team Collaboration** | No access isolation or heavy SaaS subscriptions | **Invite-Code Teams + Multi-Tenant Isolation**, backed by single-file SQLite & one-liner Docker Compose |

---

## Visual Showcase

<table>
  <tr>
    <td width="50%">
      <img src="./assets/preview_assemble.png" alt="One-Click BOM Assembly & Disassembly" />
      <p align="center"><b>One-Click BOM Assembly & Return</b><br />Lock idle modules to active builds without losing total stock counts</p>
    </td>
    <td width="50%">
      <img src="./assets/preview_pdfjs.png" alt="Self-Hosted PDF.js Schematic Preview" />
      <p align="center"><b>Self-Hosted PDF.js Datasheet Hub</b><br />In-browser canvas rendering bypasses download managers & mobile quirks</p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="./assets/preview_mcp.png" alt="MCP Local Folder Scanner & Cloud Push" />
      <p align="center"><b>MCP Local Kit Folder Ingestion</b><br />Scan dev-board SDK folders and push structured parts + PDFs via AI Agent</p>
    </td>
    <td width="50%">
      <img src="./assets/preview_openapi.png" alt="OpenAPI 3.1 Interactive Documentation" />
      <p align="center"><b>OpenAPI 3.1 Interactive API Docs</b><br />74 strongly-typed FastAPI endpoints backed by 17 end-to-end tests</p>
    </td>
  </tr>
</table>

---

## Key Features

- **Reusable Hardware Asset Pool**: Separates `Total / Reserved / Idle` quantities, with dual "My Parts vs. Team Pool" counters and collapsible dev-kit bundles.
- **Self-Hosted PDF.js Datasheet Center**: Upload multiple PDF / PNG / JPG / MD / TXT files per part; owners can manage files while teammates enjoy read-only inline preview and download.
- **AI Hardware Reuse Advisor**: Works with any OpenAI-compatible provider (DeepSeek, Qwen, Kimi, Gemini, Ollama, etc.); supports masked team-shared API keys, BOM reuse review (auto-filtering consumables like jumper wires), and one-click "Idea → Project BOM" generation.
- **Dual-Tool MCP Server (JSON-RPC 2.0 over stdio)**:
  - `read_hardware_inventory`: Gives coding agents real-time access to idle parts, pinout notes, and attached manuals.
  - `ingest_hardware_to_vps`: Scans local dev-kit folders, guides interactive confirmation, and uploads parts + manuals with strict cross-kit merge isolation and a `manuals_only` backfill mode.
- **Multi-Tenant Isolation & Zero-Signup Guest Sandbox**: Independent user accounts, invite-code team sharing, ephemeral guest sandboxes (auto-cleaned on exit), and admin perspective switching.
- **Global Memento Undo (`Ctrl+Z`)**: Atomic SQLite state snapshots paired with physical manual directory restoration—recover deleted parts, kits, or datasheets in one click.
- **Zero-Build Responsive Frontend**: Pure HTML5 / CSS3 / ES Modules + inline monochrome SVG icons, adapting cleanly to mobile cards (`≤ 768px`).

---

## Quick Start

### Option 1: Docker Compose (Recommended)

```bash
git clone https://github.com/Cyclohexi/PartBox.git
cd PartBox
docker compose up -d --build
```

Open `http://localhost:8000` (Swagger OpenAPI docs at `http://localhost:8000/docs`). SQLite data and uploaded manuals persist in `./data`.

> **Security Tip:** Always set a strong admin password in production:
> ```bash
> PARTBOX_ADMIN_PASSWORD=your_strong_password docker compose up -d --build
> ```

### Option 2: Run Locally with Python

Requires Python 3.11+:

```bash
git clone https://github.com/Cyclohexi/PartBox.git
cd PartBox
pip install -r requirements.txt
python run.py --open
```

- Bind on LAN / VPS: `python run.py --host 0.0.0.0 --port 8000`
- Windows users can also double-click `一键启动PartBox.bat`.

---

## MCP Integration (Cursor / Claude Desktop / Antigravity)

After logging into the PartBox web UI, open **`AI & MCP` → `MCP Setup & Debug`** to copy a pre-filled JSON snippet for your account, or configure it manually:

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

Then ask your AI coding agent directly:
- *"Check my PartBox inventory for idle MCUs and sensors, and propose a zero-cost prototype BOM."*
- *"Scan my local STM32 kit folder and push all modules and schematics to PartBox."*

---

## Environment Variables

| Variable | Description | Default |
| :--- | :--- | :--- |
| `PARTBOX_ADMIN_PASSWORD` | Initial password for the built-in `root` admin account (change in production) | `admin123` |
| `PARTBOX_PORT` | Host port exposed by `docker-compose.yml` | `8000` |
| `PARTBOX_REMOTE_URL` | Target PartBox URL used by `mcp_server.py` | `http://127.0.0.1:8000` |
| `PARTBOX_USERNAME` | Username for automated MCP login | — |
| `PARTBOX_PASSWORD` | Password for automated MCP login | — |

---

## Automated Tests

```bash
python -m pytest -v
```

Covers multi-tenant isolation, BOM assembly/disassembly, cross-kit merge protection, `manuals_only` backfill, `Ctrl+Z` Memento undo, and MCP ingestion workflows (`17/17 passing`).

---

## Acknowledgments

Product vision, UX direction, and engineering decisions were led by the author, built in collaboration with **[Google Antigravity](https://github.com/google-antigravity)** across full-stack iteration, MCP integration, automated testing, and deployment workflows.

---

## License

Released under the [MIT License](./LICENSE). Issues, pull requests, and stars are always welcome!
