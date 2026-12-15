"""SQLite V2.0 数据库初始化、迁移与电赛三人组种子数据。"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import hmac
from pathlib import Path
from typing import Iterator, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "partbox.db"

REQUEST_DB_OVERRIDE: ContextVar[Optional[Path]] = ContextVar("partbox_db_override", default=None)
CURRENT_USER_ID: ContextVar[Optional[str]] = ContextVar("partbox_current_user_id", default=None)
REAL_USER_ID: ContextVar[Optional[str]] = ContextVar("partbox_real_user_id", default=None)
IS_ADMIN_SESSION: ContextVar[bool] = ContextVar("partbox_is_admin", default=False)
IS_GUEST_SESSION: ContextVar[bool] = ContextVar("partbox_is_guest", default=False)


def get_base_data_dir() -> Path:
    env_path = os.environ.get("PARTBOX_DB_PATH")
    return Path(env_path).parent if env_path else (BASE_DIR / "data")


def get_db_path() -> Path:
    override = REQUEST_DB_OVERRIDE.get()
    if override is not None:
        return override
    env_path = os.environ.get("PARTBOX_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def hash_password(password: str) -> str:
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt.encode("ascii"), 100_000).hex()
    return f"pbkdf2_sha256${salt}${dk}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    parts = stored.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_dk = parts
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt.encode("ascii"), 100_000).hex()
    return hmac.compare_digest(dk, expected_dk)


def is_same_team(conn: sqlite3.Connection, user_a: Optional[str], user_b: Optional[str]) -> bool:
    if not user_a or not user_b:
        return False
    if user_a == user_b:
        return True
    row = conn.execute(
        """
        SELECT 1 FROM team_members tm1
        JOIN team_members tm2 ON tm1.team_id = tm2.team_id
        WHERE tm1.user_id = ? AND tm2.user_id = ?
        LIMIT 1
        """,
        (user_a, user_b),
    ).fetchone()
    return row is not None


def can_view_part(conn: sqlite3.Connection, viewer_id: str, part_row: sqlite3.Row) -> bool:
    owner_id = part_row["owner_id"]
    if owner_id == viewer_id:
        return True
    return bool(part_row["shared"]) and is_same_team(conn, viewer_id, owner_id)


def get_manuals_dir() -> Path:
    return get_db_path().parent / "manuals"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def get_connection() -> sqlite3.Connection:
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_V2_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL DEFAULT '',
    password_plain TEXT NOT NULL DEFAULT '',
    role_tag TEXT NOT NULL DEFAULT '硬件开发',
    friend_code TEXT NOT NULL DEFAULT '',
    avatar_color TEXT NOT NULL DEFAULT 'blue',
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teams (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    invite_code TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_members (
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member',
    joined_at TEXT NOT NULL,
    PRIMARY KEY(team_id, user_id)
);

CREATE TABLE IF NOT EXISTS groups (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    icon TEXT NOT NULL DEFAULT '📦',
    color TEXT NOT NULL DEFAULT 'blue',
    sort_order INTEGER NOT NULL DEFAULT 0,
    owner_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    lcsc_code TEXT NOT NULL DEFAULT '',
    group_id TEXT REFERENCES groups(id) ON DELETE SET NULL,
    package TEXT NOT NULL DEFAULT '',
    voltage TEXT NOT NULL DEFAULT '',
    location_note TEXT NOT NULL DEFAULT '',
    owner_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    shared INTEGER NOT NULL DEFAULT 1,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK(quantity >= 0),
    unit TEXT NOT NULL DEFAULT '个',
    unit_price REAL NOT NULL DEFAULT 0.0 CHECK(unit_price >= 0),
    price_source TEXT NOT NULL DEFAULT '',
    kit_name TEXT NOT NULL DEFAULT '',
    supplier TEXT NOT NULL DEFAULT '',
    pinout_notes TEXT NOT NULL DEFAULT '',
    datasheet_url TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS part_manuals (
    id TEXT PRIMARY KEY,
    part_id TEXT NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    file_size INTEGER NOT NULL DEFAULT 0,
    uploaded_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planning',
    description TEXT NOT NULL DEFAULT '',
    owner_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    team_id TEXT REFERENCES teams(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bom_items (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    part_id TEXT REFERENCES parts(id) ON DELETE SET NULL,
    part_name TEXT NOT NULL,
    model_spec TEXT NOT NULL DEFAULT '',
    lcsc_code TEXT NOT NULL DEFAULT '',
    required_qty INTEGER NOT NULL CHECK(required_qty >= 1),
    allocated_qty INTEGER NOT NULL DEFAULT 0 CHECK(allocated_qty >= 0),
    estimated_price REAL NOT NULL DEFAULT 0.0,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asset_logs (
    id TEXT PRIMARY KEY,
    part_id TEXT NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
    actor_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    change_type TEXT NOT NULL,
    delta INTEGER NOT NULL,
    before_qty INTEGER NOT NULL,
    after_qty INTEGER NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_models (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    api_base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    owner_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    shared_with_team INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_ai_prefs (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    ai_mode TEXT NOT NULL DEFAULT 'auto',
    active_model_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS ai_logs (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    scope TEXT NOT NULL,
    prompt_summary TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    adopted INTEGER NOT NULL DEFAULT 0,
    owner_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "ai_mode": "auto",
    "api_base_url": "https://api.deepseek.com/v1",
    "api_key": "",
    "model": "deepseek-chat",
}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _migrate_v1_if_needed(conn: sqlite3.Connection) -> None:
    """若检测到 V1 旧库（有 parts 但无 users 表），平滑升级保留已有物料与项目数据。"""
    has_parts = _table_exists(conn, "parts")
    has_users = _table_exists(conn, "users")
    if not has_parts or has_users:
        return

    now = utc_now()
    conn.execute("PRAGMA foreign_keys = OFF;")
    conn.execute("ALTER TABLE locations RENAME TO _v1_locations")
    conn.execute("ALTER TABLE parts RENAME TO _v1_parts")
    conn.execute("ALTER TABLE projects RENAME TO _v1_projects")
    conn.execute("ALTER TABLE bom_items RENAME TO _v1_bom_items")
    if _table_exists(conn, "stock_logs"):
        conn.execute("ALTER TABLE stock_logs RENAME TO _v1_stock_logs")

    conn.executescript(SCHEMA_V2_SQL)
    _seed_users_and_groups(conn, now)

    cat_to_group = {
        "主控芯片/开发板": "grp_mcu",
        "传感器": "grp_sensor",
        "显示与交互": "grp_display",
        "驱动与电源": "grp_power",
        "被动元件": "grp_passive",
        "接插件/线材": "grp_passive",
        "工具与调试": "grp_tools",
    }

    loc_map = {
        r["id"]: f"{r['code']} {r['name']}".strip()
        for r in conn.execute("SELECT * FROM _v1_locations").fetchall()
    }

    for r in conn.execute("SELECT * FROM _v1_parts").fetchall():
        gid = cat_to_group.get(r["category"], "grp_passive")
        loc_note = loc_map.get(r["location_id"], "")
        conn.execute(
            """
            INSERT INTO parts (
                id, name, model, lcsc_code, group_id, package, voltage, location_note,
                owner_id, shared, quantity, unit, unit_price, supplier,
                pinout_notes, datasheet_url, tags, created_at, updated_at
            ) VALUES (?, ?, ?, '', ?, ?, ?, ?, 'usr_me', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                r["id"], r["name"], r["model"], gid, r["package"], r["voltage"], loc_note,
                r["quantity"], r["unit"], r["unit_price"], r["supplier"], r["pinout_notes"],
                r["datasheet_url"], r["tags"], r["created_at"], r["updated_at"],
            ),
        )

    for r in conn.execute("SELECT * FROM _v1_projects").fetchall():
        st = "disassembled" if r["status"] == "completed" else r["status"]
        conn.execute(
            "INSERT INTO projects (id, name, status, description, owner_id, team_id, created_at, updated_at) VALUES (?, ?, ?, ?, 'usr_me', 'team_edc01', ?, ?)",
            (r["id"], r["name"], st, r["description"], r["created_at"], r["updated_at"]),
        )

    for r in conn.execute("SELECT * FROM _v1_bom_items").fetchall():
        conn.execute(
            """
            INSERT INTO bom_items (
                id, project_id, part_id, part_name, model_spec, lcsc_code, required_qty, allocated_qty, estimated_price, note, created_at
            ) VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)
            """,
            (r["id"], r["project_id"], r["part_id"], r["part_name"], r["model_spec"], r["required_qty"], r["allocated_qty"], r["estimated_price"], r["note"], r["created_at"]),
        )

    for t in ("_v1_stock_logs", "_v1_bom_items", "_v1_projects", "_v1_parts", "_v1_locations"):
        if _table_exists(conn, t):
            conn.execute(f"DROP TABLE {t}")
    conn.execute("PRAGMA foreign_keys = ON;")


def init_db(seed_admin: bool = True) -> None:
    with db_session() as conn:
        _migrate_v1_if_needed(conn)
        conn.executescript(SCHEMA_V2_SQL)
        part_cols = {r["name"] for r in conn.execute("PRAGMA table_info(parts)").fetchall()}
        if "location_note" not in part_cols:
            conn.execute("ALTER TABLE parts ADD COLUMN location_note TEXT NOT NULL DEFAULT ''")
        if "price_source" not in part_cols:
            conn.execute("ALTER TABLE parts ADD COLUMN price_source TEXT NOT NULL DEFAULT ''")
        if "kit_name" not in part_cols:
            conn.execute("ALTER TABLE parts ADD COLUMN kit_name TEXT NOT NULL DEFAULT ''")
        if _table_exists(conn, "locations") and "location_id" in part_cols:
            conn.execute(
                """
                UPDATE parts
                SET location_note = COALESCE(
                    (SELECT TRIM(l.code || ' ' || l.name) FROM locations l WHERE l.id = parts.location_id),
                    ''
                )
                WHERE location_note = '' AND location_id IS NOT NULL
                """
            )
        conn.execute("UPDATE users SET name = '队长' WHERE id = 'usr_me' AND name = '我'")
        # 修复历史种子数据中不准确的立创 C 编号
        conn.execute("UPDATE parts SET lcsc_code = 'C22362630' WHERE id = 'prt_mspm0' AND lcsc_code = 'C529055'")
        conn.execute("UPDATE parts SET lcsc_code = 'C88224' WHERE id = 'prt_tb6612' AND lcsc_code = 'C65341'")
        for pid, fake_code in (
            ("prt_oled", "C512349"),
            ("prt_ntc", "C118590"),
            ("prt_stlink", "C49312"),
            ("prt_k230", "C541880"),
            ("prt_motor", "C991002"),
        ):
            conn.execute("UPDATE parts SET lcsc_code = '' WHERE id = ? AND lcsc_code = ?", (pid, fake_code))
        conn.execute(
            """
            UPDATE parts
            SET price_source = '立创开发板'
            WHERE price_source = '' AND UPPER(lcsc_code) IN ('C42378531', 'C22751549', 'C41430228', 'C22371244')
            """
        )
        conn.execute("UPDATE parts SET price_source = '立创商城' WHERE price_source = '' AND lcsc_code != ''")
        for prefix in ("套装入库：", "MCP 套装推送：", "MCP 资料夹扫描推送："):
            conn.execute(
                """
                UPDATE parts
                SET kit_name = COALESCE(
                    (
                        SELECT TRIM(SUBSTR(al.note, LENGTH(?) + 1))
                        FROM asset_logs al
                        WHERE al.part_id = parts.id AND al.note LIKE ?
                        ORDER BY al.created_at DESC
                        LIMIT 1
                    ),
                    ''
                )
                WHERE kit_name = ''
                  AND EXISTS (SELECT 1 FROM asset_logs al WHERE al.part_id = parts.id AND al.note LIKE ?)
                """,
                (prefix, f"{prefix}%", f"{prefix}%"),
            )
        user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "username" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN username TEXT NOT NULL DEFAULT ''")
        if "password_hash" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN password_hash TEXT NOT NULL DEFAULT ''")
        if "password_plain" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN password_plain TEXT NOT NULL DEFAULT ''")
        if "is_admin" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(LOWER(username)) WHERE username != ''")

        grp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(groups)").fetchall()}
        if "owner_id" not in grp_cols:
            conn.execute("ALTER TABLE groups ADD COLUMN owner_id TEXT REFERENCES users(id) ON DELETE CASCADE")

        mdl_cols = {r["name"] for r in conn.execute("PRAGMA table_info(ai_models)").fetchall()}
        if "owner_id" not in mdl_cols:
            conn.execute("ALTER TABLE ai_models ADD COLUMN owner_id TEXT REFERENCES users(id) ON DELETE CASCADE")
        if "shared_with_team" not in mdl_cols:
            conn.execute("ALTER TABLE ai_models ADD COLUMN shared_with_team INTEGER NOT NULL DEFAULT 1")
        conn.execute("UPDATE ai_models SET owner_id = 'usr_me' WHERE owner_id IS NULL")

        log_cols = {r["name"] for r in conn.execute("PRAGMA table_info(ai_logs)").fetchall()}
        if "owner_id" not in log_cols:
            conn.execute("ALTER TABLE ai_logs ADD COLUMN owner_id TEXT REFERENCES users(id) ON DELETE SET NULL")

        for key, val in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                (key, val),
            )
        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count == 0:
            _seed_v2_data(conn)

        default_pw_hash = hash_password("123456")
        for uid, uname in (("usr_me", "captain"), ("usr_lin", "lin"), ("usr_chen", "chen")):
            row_u = conn.execute(
                "SELECT username, password_hash, password_plain FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
            if row_u is not None and not row_u["username"]:
                conn.execute(
                    "UPDATE users SET username = ?, password_hash = ?, password_plain = ? WHERE id = ?",
                    (uname, row_u["password_hash"] or default_pw_hash, row_u["password_plain"] or "123456", uid),
                )
            elif row_u is not None and not row_u["password_plain"] and verify_password("123456", row_u["password_hash"]):
                conn.execute(
                    "UPDATE users SET password_plain = '123456' WHERE id = ?",
                    (uid,),
                )

        if seed_admin:
            default_admin_pw = os.environ.get("PARTBOX_ADMIN_PASSWORD", "admin123")
            root_row = conn.execute(
                "SELECT id, password_hash, password_plain FROM users WHERE LOWER(username) = 'root'"
            ).fetchone()
            now_ts = utc_now()
            if root_row is None:
                root_hash = hash_password(default_admin_pw)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO users (
                        id, name, username, password_hash, password_plain,
                        role_tag, friend_code, avatar_color, is_admin, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    ("usr_root", "管理员", "root", root_hash, default_admin_pw, "系统管理员", "PB-ROOT", "rose", now_ts),
                )
                root_uid = "usr_root"
            else:
                root_uid = root_row["id"]
                conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (root_uid,))
                if not root_row["password_hash"]:
                    conn.execute(
                        "UPDATE users SET password_hash = ?, password_plain = ? WHERE id = ?",
                        (hash_password(default_admin_pw), default_admin_pw, root_uid),
                    )
            if conn.execute("SELECT 1 FROM teams WHERE id = 'team_edc01'").fetchone() is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO team_members (team_id, user_id, role, joined_at) VALUES ('team_edc01', ?, 'member', ?)",
                    (root_uid, now_ts),
                )


def _seed_users_and_groups(conn: sqlite3.Connection, now: str) -> None:
    users = [
        ("usr_me", "队长", "单片机与控制", "PB-ME01", "blue"),
        ("usr_lin", "林同学", "视觉与算法", "PB-LN02", "emerald"),
        ("usr_chen", "陈同学", "硬件与PCB", "PB-CH03", "violet"),
    ]
    for uid, name, role, fcode, color in users:
        conn.execute(
            "INSERT OR IGNORE INTO users (id, name, role_tag, friend_code, avatar_color, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, name, role, fcode, color, now),
        )

    conn.execute(
        "INSERT OR IGNORE INTO teams (id, name, invite_code, description, created_by, created_at) VALUES (?, ?, ?, ?, 'usr_me', ?)",
        ("team_edc01", "电赛三人小队", "EDC2026", "国赛/省赛备赛三人协同硬件共享池（控制 + 视觉 + 电源PCB）", now),
    )
    for uid, role in [("usr_me", "leader"), ("usr_lin", "member"), ("usr_chen", "member")]:
        conn.execute(
            "INSERT OR IGNORE INTO team_members (team_id, user_id, role, joined_at) VALUES ('team_edc01', ?, ?, ?)",
            (uid, role, now),
        )

    groups = [
        ("grp_mcu", "主控与开发板", "🎛️", "blue", 1),
        ("grp_sensor", "传感器与视觉", "📡", "emerald", 2),
        ("grp_display", "显示与交互", "🖥️", "violet", 3),
        ("grp_power", "电机与电源驱动", "⚡", "amber", 4),
        ("grp_passive", "阻容与接插件", "🔩", "slate", 5),
        ("grp_tools", "调试工具", "🛠️", "rose", 6),
    ]
    for gid, name, icon, color, order in groups:
        conn.execute(
            "INSERT OR IGNORE INTO groups (id, name, icon, color, sort_order, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (gid, name, icon, color, order, now),
        )


def _seed_v2_data(conn: sqlite3.Connection) -> None:
    now = utc_now()
    _seed_users_and_groups(conn, now)

    parts = [
        (
            "prt_stm32", "STM32F103C8T6 最小系统板", "STM32F103C8T6", "C8734", "grp_mcu",
            "LQFP-48 核心板", "3.3V", "桌左A-01盒", "usr_me", 1, 3, "块", 9.8,
            "优信电子", "SWDIO=PA13, SWCLK=PA14; 板载LED=PC13; BOOT0接GND", ["STM32", "ARM"],
        ),
        (
            "prt_mspm0", "MSPM0G3507 电赛核心板", "MSPM0G3507SPTR", "C22362630", "grp_mcu",
            "LQFP-48 核心板", "3.3V", "桌左A-01盒", "usr_me", 1, 2, "块", 18.5,
            "立创开源", "TI电赛推荐主控；支持双路12位ADC与高精PWM，CCS/Keil可开发", ["电赛", "TI", "MSPM0"],
        ),
        (
            "prt_oled", "0.96寸 OLED 显示屏 (SSD1306)", "SSD1306-4Pin-I2C", "", "grp_display",
            "4Pin 模块", "3.3V~5V", "B-01蓝色零件盒", "usr_me", 1, 2, "块", 8.5,
            "优信电子", "软件I2C常用: SCL=PB6, SDA=PB7, 写地址 0x78 (7位0x3C)", ["OLED", "I2C"],
        ),
        (
            "prt_ntc", "NTC 10K 热敏电阻模块", "NTC-MF52-10K", "", "grp_sensor",
            "2Pin 探头模块", "3.3V", "桌左A-02传感器格", "usr_me", 1, 5, "个", 2.2,
            "立创商城", "10KΩ串联分压接ADC；B值3950；25℃阻值10KΩ", ["温控", "ADC"],
        ),
        (
            "prt_tb6612", "TB6612FNG 双路电机驱动", "TB6612FNG", "C88224", "grp_power",
            "SSOP-24 模块", "VM 4.5~13.5V / 3.3V", "B-01蓝色零件盒", "usr_me", 1, 2, "块", 6.5,
            "优信电子", "STBY必须拉高至3.3V才能工作；PWMA/B接PWM，AIN1/2控方向", ["电机驱动", "PWM"],
        ),
        (
            "prt_stlink", "ST-Link V2 烧录调试器", "ST-LINK/V2-Mini", "", "grp_tools",
            "铝合金U盘款", "3.3V / 5V", "桌左A-01盒", "usr_me", 1, 2, "个", 13.5,
            "野火电子", "4线接法: 3.3V, GND, SWDIO, SWCLK", ["烧录器", "SWD"],
        ),
        (
            "prt_k230", "CanMV K230 视觉识别模块", "K230-CanMV", "", "grp_sensor",
            "视觉模组", "5V USB-C", "桌左A-02传感器格", "usr_lin", 1, 1, "套", 149.0,
            "嘉楠官方", "UART3 TX/RX 与主控通信(115200bps)；自带图像识别与矩形框检测", ["视觉", "电赛", "K230"],
        ),
        (
            "prt_mpu6050", "MPU6050 六轴陀螺仪模块", "MPU-6050", "C24112", "grp_sensor",
            "QFN-24 模块", "3.3V~5V", "桌左A-02传感器格", "usr_lin", 1, 2, "块", 7.8,
            "优信电子", "I2C默认地址0x68(AD0接地)；DMP姿态解算或互补滤波输出偏航角", ["IMU", "陀螺仪"],
        ),
        (
            "prt_lm2596", "LM2596S 可调降压稳压模块", "LM2596S-ADJ", "C347420", "grp_power",
            "TO-263 模块", "输入4.5~40V -> 可调", "B-02电源阻容盒", "usr_chen", 1, 3, "块", 4.2,
            "立创商城", "最大持续电流2A；电机供电从12V电池降压到5V/6V先调电位器再接负载", ["电源", "DC-DC"],
        ),
        (
            "prt_motor", "JGB37-520 编码器减速电机", "JGB37-520-12V", "", "grp_power",
            "37mm 电机+霍尔编码器", "12V", "B-01蓝色零件盒", "usr_chen", 1, 2, "个", 36.0,
            "轮趣科技", "AB相正交编码器需接3.3V上拉进定时器编码器模式；12V供电切勿直连MCU", ["编码器", "电机", "小车"],
        ),
    ]

    for (
        pid, name, model, lcsc, gid, pkg, volt, loc_note, oid, shared,
        qty, unit, price, sup, pinout, tags
    ) in parts:
        conn.execute(
            """
            INSERT INTO parts (
                id, name, model, lcsc_code, group_id, package, voltage, location_note,
                owner_id, shared, quantity, unit, unit_price, supplier,
                pinout_notes, datasheet_url, tags, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
            """,
            (
                pid, name, model, lcsc, gid, pkg, volt, loc_note, oid, shared,
                qty, unit, price, sup, pinout, json.dumps(tags, ensure_ascii=False), now, now,
            ),
        )
        conn.execute(
            """
            INSERT INTO asset_logs (
                id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
            ) VALUES (?, ?, ?, 'in', ?, 0, ?, NULL, '初始入库建档', ?)
            """,
            (new_id("log"), pid, oid, qty, qty, now),
        )

    proj_id = "prj_temp01"
    conn.execute(
        """
        INSERT INTO projects (id, name, status, description, owner_id, team_id, created_at, updated_at)
        VALUES (?, ?, 'active', ?, 'usr_me', 'team_edc01', ?, ?)
        """,
        (
            proj_id,
            "STM32 智能温控实验节点",
            "当前正在桌面调试，占用 1 套 STM32 + OLED + TB6612；做完可点击「一键拆机回库」释放硬件复用。",
            now,
            now,
        ),
    )

    bom_rows = [
        ("bom_01", proj_id, "prt_stm32", "STM32F103C8T6 最小系统板", "STM32F103C8T6", "C8734", 1, 1, 9.8, "主控核心板"),
        ("bom_02", proj_id, "prt_oled", "0.96寸 OLED 显示屏 (SSD1306)", "SSD1306-4Pin-I2C", "C512349", 1, 1, 8.5, "显示当前温度与PWM"),
        ("bom_03", proj_id, "prt_tb6612", "TB6612FNG 双路电机驱动", "TB6612FNG", "C65341", 1, 1, 6.5, "驱动散热风扇"),
        ("bom_04", proj_id, None, "有源蜂鸣器模块 3.3V", "Buzzer-3.3V-Low", "C91020", 1, 0, 2.5, "超温报警（待补入库）"),
    ]
    for bid, pid, part_id, pname, mspec, lcsc, rqty, aqty, eprice, note in bom_rows:
        conn.execute(
            """
            INSERT INTO bom_items (
                id, project_id, part_id, part_name, model_spec, lcsc_code,
                required_qty, allocated_qty, estimated_price, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (bid, pid, part_id, pname, mspec, lcsc, rqty, aqty, eprice, note, now),
        )
        if part_id and aqty > 0:
            conn.execute(
                """
                INSERT INTO asset_logs (
                    id, part_id, actor_id, change_type, delta, before_qty, after_qty, project_id, note, created_at
                ) VALUES (?, ?, 'usr_me', 'assemble', 0, ?, ?, ?, '项目装配占用（可拆机归库）', ?)
                """,
                (new_id("log"), part_id, 0, aqty, pid, now),
            )
