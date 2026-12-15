"""Pydantic v2 V2.0 请求与响应数据模型（无低库存预警，支持自定义分组、三人共享、可复用装配拆机与AI顾问）。"""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator

ProjectStatus = Literal["planning", "active", "disassembled"]
StockAdjustType = Literal["in", "scrap", "adjust"]
ScopeType = Literal["mine", "team"]
AISettingMode = Literal["auto", "offline"]


def _clean_tags(tags: list[str]) -> list[str]:
    res: list[str] = []
    seen: set[str] = set()
    for raw in tags[:12]:
        t = raw.strip()[:24]
        if t and t not in seen:
            seen.add(t)
            res.append(t)
    return res


# ---------- Users & 3-Person Teams ----------

class UserCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    role_tag: str = Field(default="硬件开发", max_length=40)
    avatar_color: str = Field(default="blue", max_length=20)


class UserOut(BaseModel):
    id: str
    name: str
    username: str = ""
    role_tag: str
    avatar_color: str
    is_admin: bool = False
    created_at: str


class AuthRegisterRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=40)
    password: str = Field(default="", max_length=200)
    name: str = Field(default="", max_length=40)
    role_tag: str = Field(default="硬件开发", max_length=40)


class AuthLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=40)
    password: str = Field(default="", max_length=200)


class AuthChangePasswordRequest(BaseModel):
    old_password: str = Field(default="", max_length=200)
    new_password: str = Field(default="", max_length=200)


class TeamCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)
    created_by: str = Field(default="usr_me")


class TeamJoinRequest(BaseModel):
    invite_code: str = Field(..., min_length=3, max_length=24)
    user_id: str = Field(..., min_length=1)


class TeamMemberAddRequest(BaseModel):
    actor_id: str = Field(..., min_length=1)
    user_id: str = Field(..., min_length=1)


class TeamTransferLeaderRequest(BaseModel):
    actor_id: str = Field(..., min_length=1)
    new_leader_id: str = Field(..., min_length=1)


# ---------- Custom Groups ----------

class GroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    icon: str = Field(default="📦", max_length=8)
    color: str = Field(default="blue", max_length=20)


class GroupUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    icon: Optional[str] = Field(default=None, max_length=8)
    color: Optional[str] = Field(default=None, max_length=20)


class GroupOut(BaseModel):
    id: str
    name: str
    icon: str
    color: str
    sort_order: int
    part_count: int = 0
    created_at: str


# ---------- Parts (Reusable Hardware Assets) ----------

class PartCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    model: str = Field(default="", max_length=80)
    lcsc_code: str = Field(default="", max_length=32)
    group_id: Optional[str] = None
    package: str = Field(default="", max_length=40)
    voltage: str = Field(default="", max_length=40)
    location_note: str = Field(default="", max_length=80)
    owner_id: str = Field(default="usr_me")
    shared: bool = True
    quantity: int = Field(default=1, ge=0, le=1000000)
    unit: str = Field(default="个", min_length=1, max_length=12)
    unit_price: float = Field(default=0.0, ge=0.0, le=1000000.0)
    price_source: str = Field(default="", max_length=40)
    kit_name: str = Field(default="", max_length=120)
    supplier: str = Field(default="", max_length=80)
    pinout_notes: str = Field(default="", max_length=2000)
    datasheet_url: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: list[str]) -> list[str]:
        return _clean_tags(v)


class PartUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    model: Optional[str] = Field(default=None, max_length=80)
    lcsc_code: Optional[str] = Field(default=None, max_length=32)
    group_id: Optional[str] = None
    clear_group: bool = False
    package: Optional[str] = Field(default=None, max_length=40)
    voltage: Optional[str] = Field(default=None, max_length=40)
    location_note: Optional[str] = Field(default=None, max_length=80)
    shared: Optional[bool] = None
    quantity: Optional[int] = Field(default=None, ge=0, le=1000000)
    unit: Optional[str] = Field(default=None, min_length=1, max_length=12)
    unit_price: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    price_source: Optional[str] = Field(default=None, max_length=40)
    kit_name: Optional[str] = Field(default=None, max_length=120)
    supplier: Optional[str] = Field(default=None, max_length=80)
    pinout_notes: Optional[str] = Field(default=None, max_length=2000)
    datasheet_url: Optional[str] = Field(default=None, max_length=500)
    tags: Optional[list[str]] = None

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return _clean_tags(v) if v is not None else None


class PartOut(BaseModel):
    id: str
    name: str
    model: str
    lcsc_code: str
    group_id: Optional[str]
    group_name: Optional[str] = None
    group_icon: Optional[str] = None
    package: str
    voltage: str
    location_note: str = ""
    owner_id: Optional[str] = None
    owner_name: Optional[str] = None
    shared: bool
    quantity: int
    in_use_qty: int = 0
    available_qty: int = 0
    active_projects: list[str] = Field(default_factory=list)
    unit: str
    unit_price: float
    price_source: str = ""
    kit_name: str = ""
    supplier: str
    pinout_notes: str
    datasheet_url: str
    manual_count: int = 0
    tags: list[str]
    created_at: str
    updated_at: str


class PartManualOut(BaseModel):
    id: str
    part_id: str
    title: str
    filename: str
    content_type: str
    file_size: int
    uploaded_by: Optional[str] = None
    uploaded_by_name: Optional[str] = None
    url: str
    created_at: str


class StockAdjustRequest(BaseModel):
    change_type: StockAdjustType
    amount: int = Field(..., ge=0, le=1000000)
    unit_price: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    actor_id: str = Field(default="usr_me")
    note: str = Field(default="", max_length=300)


class AssetLogOut(BaseModel):
    id: str
    part_id: str
    part_name: str
    part_model: str
    actor_name: Optional[str] = None
    change_type: str
    delta: int
    before_qty: int
    after_qty: int
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    note: str
    created_at: str


# ---------- Smart Import ----------

class ImportParseRequest(BaseModel):
    raw_text: str = Field(..., min_length=1, max_length=50000)


class KitResolveRequest(BaseModel):
    kit_id: Optional[str] = None
    query: str = Field(default="", max_length=200)
    paid_price: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    use_ai: bool = True


class ParsedPartItem(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    model: str = Field(default="", max_length=80)
    lcsc_code: str = Field(default="", max_length=32)
    group_name: str = Field(default="其他", max_length=40)
    package: str = Field(default="", max_length=40)
    voltage: str = Field(default="", max_length=40)
    quantity: int = Field(default=1, ge=1, le=1000000)
    unit: str = Field(default="个", min_length=1, max_length=12)
    unit_price: float = Field(default=0.0, ge=0.0, le=1000000.0)
    price_source: str = Field(default="", max_length=40)
    kit_name: str = Field(default="", max_length=120)
    matched_part_id: Optional[str] = None
    matched_part_name: Optional[str] = None
    matched_current_qty: Optional[int] = None


class ImportCommitRequest(BaseModel):
    location_note: str = Field(default="", max_length=80)
    owner_id: str = Field(default="usr_me")
    shared: bool = True
    supplier: str = Field(default="", max_length=80)
    kit_name: str = Field(default="", max_length=120)
    note: str = Field(default="订单批量导入", max_length=300)
    merge_existing: bool = True
    items: list[ParsedPartItem] = Field(..., min_length=1, max_length=300)


# ---------- Projects & Reusable BOM ----------

class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    status: ProjectStatus = "planning"
    description: str = Field(default="", max_length=600)
    owner_id: str = Field(default="usr_me")
    team_id: Optional[str] = "team_edc01"


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    status: Optional[ProjectStatus] = None
    description: Optional[str] = Field(default=None, max_length=600)


class BOMItemCreate(BaseModel):
    part_id: Optional[str] = None
    part_name: str = Field(..., min_length=1, max_length=120)
    model_spec: str = Field(default="", max_length=80)
    lcsc_code: str = Field(default="", max_length=32)
    required_qty: int = Field(..., ge=1, le=100000)
    estimated_price: float = Field(default=0.0, ge=0.0, le=1000000.0)
    note: str = Field(default="", max_length=300)


class BOMItemUpdate(BaseModel):
    part_id: Optional[str] = None
    unlink_part: bool = False
    part_name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    model_spec: Optional[str] = Field(default=None, max_length=80)
    lcsc_code: Optional[str] = Field(default=None, max_length=32)
    required_qty: Optional[int] = Field(default=None, ge=1, le=100000)
    estimated_price: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    note: Optional[str] = Field(default=None, max_length=300)


class BOMItemOut(BaseModel):
    id: str
    project_id: str
    part_id: Optional[str]
    part_name: str
    model_spec: str
    lcsc_code: str
    required_qty: int
    allocated_qty: int
    remaining_need: int
    total_stock_qty: int
    available_qty: int
    shortage_qty: int
    owner_name: Optional[str] = None
    location_note: Optional[str] = None
    estimated_price: float
    shortage_cost: float
    status: Literal["assembled", "reusable", "shortage", "missing"]
    note: str
    created_at: str


class ProjectSummaryOut(BaseModel):
    total_required_types: int
    assembled_types: int
    reusable_types: int
    shortage_types: int
    estimated_restock_cost: float


class ProjectOut(BaseModel):
    id: str
    name: str
    status: str
    description: str
    owner_id: Optional[str] = None
    team_id: Optional[str] = None
    created_at: str
    updated_at: str
    bom_count: int = 0
    shortage_count: int = 0


class ProjectDetailOut(BaseModel):
    project: ProjectOut
    items: list[BOMItemOut]
    summary: ProjectSummaryOut


class ProjectAssembleRequest(BaseModel):
    allow_partial: bool = True
    actor_id: str = Field(default="usr_me")
    note: str = Field(default="", max_length=200)


# ---------- AI Hardware Advisor & Settings ----------

class AIModelOut(BaseModel):
    id: str
    name: str
    api_base_url: str
    model: str
    has_api_key: bool
    api_key_masked: str
    is_active: bool
    owner_id: str = ""
    owner_name: str = ""
    is_mine: bool = True
    shared_with_team: bool = True
    created_at: str


class AIModelCreate(BaseModel):
    name: str = Field(default="", max_length=80)
    api_base_url: str = Field(..., min_length=1, max_length=300)
    model: str = Field(..., min_length=1, max_length=100)
    api_key: str = Field(default="", max_length=300)
    shared_with_team: bool = True
    activate: bool = True


class AIModelUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    api_base_url: Optional[str] = Field(default=None, max_length=300)
    model: Optional[str] = Field(default=None, max_length=100)
    api_key: Optional[str] = Field(default=None, max_length=300)
    shared_with_team: Optional[bool] = None


class SettingsUpdate(BaseModel):
    ai_mode: AISettingMode = "auto"
    api_base_url: str = Field(default="https://api.deepseek.com/v1", max_length=300)
    api_key: Optional[str] = Field(default=None, max_length=300)
    model: str = Field(default="deepseek-chat", max_length=100)
    name: Optional[str] = Field(default=None, max_length=80)
    active_model_id: Optional[str] = None


class SettingsOut(BaseModel):
    ai_mode: str
    api_base_url: str
    has_api_key: bool
    api_key_masked: str
    model: str
    active_model_id: str = ""
    models: list[AIModelOut] = Field(default_factory=list)


class AIReviewRequest(BaseModel):
    project_goal: str = Field(..., min_length=2, max_length=1500)
    user_id: str = Field(default="usr_me")
    scope: ScopeType = "team"


class AIInspireRequest(BaseModel):
    preference: str = Field(default="", max_length=500)
    user_id: str = Field(default="usr_me")
    scope: ScopeType = "team"


class AIPriceLookupRequest(BaseModel):
    part_id: Optional[str] = None
    name: str = Field(default="", max_length=120)
    model: str = Field(default="", max_length=80)
    lcsc_code: str = Field(default="", max_length=32)
    group_name: str = Field(default="", max_length=60)
    extra_manual_names: list[str] = Field(default_factory=list)
    use_ai: bool = True


class AdoptBOMItem(BaseModel):
    part_id: Optional[str] = None
    part_name: str = Field(..., min_length=1, max_length=120)
    model_spec: str = Field(default="", max_length=80)
    lcsc_code: str = Field(default="", max_length=32)
    required_qty: int = Field(default=1, ge=1, le=1000)
    estimated_price: float = Field(default=0.0, ge=0.0)
    note: str = Field(default="", max_length=300)


class AdoptProjectRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=600)
    owner_id: str = Field(default="usr_me")
    log_id: Optional[str] = None
    items: list[AdoptBOMItem] = Field(default_factory=list)
