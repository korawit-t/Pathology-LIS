from pydantic import BaseModel, ConfigDict, field_validator
from datetime import date, datetime
from typing import Optional, List


# --- Schema สำหรับ Master Data ---
class APTestSimple(BaseModel):
    id: int
    name: str
    price_tier_1: float
    category: Optional[str] = None
    # Sent to an outside lab — the OUTLAB tag on the Stain Orders page
    is_external: Optional[bool] = None

    model_config = ConfigDict(from_attributes=True)


# --- Schema สำหรับการจัดการ Stain ---
class NongyneStainBase(BaseModel):
    test_id: Optional[int] = None
    slide_no: int = 1
    status: str = "pending"


class NongyneStainCreate(NongyneStainBase):
    case_id: int


class NongyneStainUpdate(BaseModel):
    status: Optional[str] = None
    is_printed: Optional[bool] = None
    test_id: Optional[int] = None
    slide_no: Optional[int] = None


class NongyneStainResponse(BaseModel):
    id: int
    case_id: int
    test_id: Optional[int]
    slide_no: int
    status: str
    is_printed: bool
    printed_at: Optional[datetime] = None
    # Result timeline (crud.stain_signoff) — read-only, never via NongyneStainUpdate
    ready_at: Optional[datetime] = None
    reported_at: Optional[datetime] = None
    released_at: Optional[datetime] = None

    # 🚩 ข้อมูลจาก Master Data (ดึงผ่าน Relationship)
    test: Optional[APTestSimple] = None

    # 🚩 ดึง Accession No จาก Case
    accession_no: Optional[str] = None

    @field_validator("accession_no", mode="before")
    @classmethod
    def get_accession_from_case(cls, v, info):
        return v

    model_config = ConfigDict(from_attributes=True)


class NongynePendingOutlabStain(BaseModel):
    """A non-gyne outlab slide waiting in External Lab → Send to Outlab
    (crud.nongyne_cyto_stain.get_pending_outlab_stains)."""
    id: int
    case_id: int
    accession_no: Optional[str] = None
    hn: Optional[str] = None
    patient_name: Optional[str] = None
    birth_date: Optional[date] = None
    scheme: Optional[str] = None
    hospital: Optional[str] = None
    is_cell_block: bool = False
    slide_no: int
    status: str
    created_at: Optional[datetime] = None
    test: Optional[APTestSimple] = None


# --- Schema สำหรับการจัดการ Batch Run (ย้อมเป็นกลุ่ม) ---
class NongyneStainRunCreate(BaseModel):
    stainer_id: str
    stain_ids: List[int]
    run_name: Optional[str] = None


# 🚩 จำกัดฟิลด์ของ User ที่โชว์ให้ Frontend เห็น (ห้ามหลุด hashed_password ออกไป)
class OperatorInfo(BaseModel):
    id: int
    full_name: Optional[str] = None
    username: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class NongyneStainOrderInfo(BaseModel):
    id: int
    accession_no: Optional[str] = None
    slide_no: Optional[int] = None
    status: Optional[str] = None
    is_printed: bool = False
    test: Optional[APTestSimple] = None

    model_config = ConfigDict(from_attributes=True)


class NongyneStainRunDetailResponse(BaseModel):
    id: int
    stain_id: int
    stain_order: Optional[NongyneStainOrderInfo] = None

    model_config = ConfigDict(from_attributes=True)


class NongyneStainRunResponse(BaseModel):
    id: int
    run_no: Optional[str] = None
    stainer_id: Optional[str] = None
    status: str
    operator_id: Optional[int] = None
    operator: Optional[OperatorInfo] = None
    created_at: datetime
    details: List[NongyneStainRunDetailResponse] = []

    model_config = ConfigDict(from_attributes=True)


class NongyneStainRunListResponse(BaseModel):
    total: int
    items: List[NongyneStainRunResponse]
    skip: int
    limit: int
