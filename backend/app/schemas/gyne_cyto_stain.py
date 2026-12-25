from pydantic import BaseModel, ConfigDict, field_validator
from datetime import datetime
from typing import Optional, List


# --- Schema สำหรับ Master Data ---
class APTestSimple(BaseModel):
    id: int
    name: str
    price_tier_1: float
    category: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


# --- Schema สำหรับการจัดการ Stain ---
class GyneStainBase(BaseModel):
    test_id: Optional[int] = None
    slide_no: int = 1
    status: str = "pending"


class GyneStainCreate(GyneStainBase):
    case_id: int


class GyneStainUpdate(BaseModel):
    status: Optional[str] = None
    is_printed: Optional[bool] = None
    test_id: Optional[int] = None
    slide_no: Optional[int] = None


class GyneStainResponse(BaseModel):
    id: int
    case_id: int
    test_id: Optional[int]
    slide_no: int
    status: str
    is_printed: bool
    printed_at: Optional[datetime] = None

    # 🚩 ข้อมูลจาก Master Data (ดึงผ่าน Relationship)
    test: Optional[APTestSimple] = None

    # 🚩 ดึง Accession No จาก Case (ใช้ Computed field หรือดึงจาก Object)
    accession_no: Optional[str] = None

    @field_validator("accession_no", mode="before")
    @classmethod
    def get_accession_from_case(cls, v, info):
        # ถ้าใน model มีการโหลด relationship 'case' มาด้วย ให้ดึงค่ามาใส่ได้เลย
        # ตัวอย่าง: record.case.accession_no
        return v

    model_config = ConfigDict(from_attributes=True)


# --- Schema สำหรับการจัดการ Batch Run (ย้อมเป็นกลุ่ม) ---
class GyneStainRunCreate(BaseModel):
    stainer_id: str
    stain_ids: List[int]
    run_name: Optional[str] = None
    # ไม่ต้องใส่ type="gyne" แล้วเพราะเราแยก Endpoint ชัดเจน


# The part of a User a run may show. Without it the whole row goes out,
# hashed_password included.
class OperatorInfo(BaseModel):
    id: int
    full_name: Optional[str] = None
    username: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class GyneStainOrderInfo(BaseModel):
    id: int
    case_id: int
    accession_no: Optional[str] = None
    slide_no: Optional[int] = None
    status: Optional[str] = None
    is_printed: Optional[bool] = False
    test: Optional[APTestSimple] = None

    model_config = ConfigDict(from_attributes=True)


class GyneStainRunDetailResponse(BaseModel):
    id: int
    stain_id: int
    stain_order: Optional[GyneStainOrderInfo] = None

    model_config = ConfigDict(from_attributes=True)


class GyneStainRunResponse(BaseModel):
    id: int
    run_no: Optional[str] = None
    stainer_id: Optional[str] = None
    status: Optional[str] = None
    operator_id: Optional[int] = None
    operator: Optional[OperatorInfo] = None
    created_at: Optional[datetime] = None
    details: List[GyneStainRunDetailResponse] = []

    model_config = ConfigDict(from_attributes=True)


class GyneStainRunListResponse(BaseModel):
    total: int
    items: List[GyneStainRunResponse]
    skip: int
    limit: int
