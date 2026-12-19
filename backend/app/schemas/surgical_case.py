# app/schemas/surgical_case.py
from typing import Optional, List
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.enums.quality_enum import QualityEnum
from app.schemas.surgical_specimen import (
    SurgicalSpecimenCreate,
    SurgicalSpecimenResponse,
)
from app.schemas.surgical_report import SurgicalReportResponse
from app.schemas.patient import PatientResponse
from app.schemas.organization import HospitalResponse, MedicalSchemeResponse, Department as DepartmentResponse
from app.schemas.user import UserResponse  # สมมติว่ามี schema user
from app.schemas.surgical_request_file import SurgicalRequestFileResponse

class SurgicalCaseBase(BaseModel):
    lab_number: Optional[str] = None
    hn: Optional[str] = None
    an: Optional[str] = None
    vn: Optional[str] = None

    hospital_id: Optional[int] = None
    department_id: Optional[int] = None
    medical_scheme_id: Optional[int] = None
    pathologist_id: Optional[int] = None

    clinical_diagnosis: Optional[str] = None
    clinician_name: Optional[str] = None
    is_express: bool = False
    is_frozen_section: bool = False
    status: Optional[str] = "registered"
    diagnosis_mode: Optional[str] = "individual"
    is_extended_fix: bool = False

    collect_at: Optional[datetime] = None

    # Quality & Storage
    stain_quality: Optional[QualityEnum] = None
    tissue_quality: Optional[QualityEnum] = None
    slide_quality: Optional[QualityEnum] = None
    quality_comment: Optional[str] = None

    specimen_storage_status: Optional[str] = None
    specimen_storage_container: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class SurgicalCaseCreate(SurgicalCaseBase):
    patient_id: int
    registrar_id: int
    # รองรับการส่งชิ้นเนื้อมาพร้อมการสร้างเคส (Bulk Create Specimens)
    specimens: List[SurgicalSpecimenCreate] = []

    @field_validator("status")
    @classmethod
    def _starts_at_registration(cls, value: Optional[str]) -> str:
        """A case is registered, or registered into extended fixation. Any
        later status belongs to the step that gives it (see
        app/utils/case_patch_guard.py)."""
        if value is None:
            return "registered"
        if value not in ("registered", "formalin_fixing"):
            raise ValueError("a new case can only be 'registered' or 'formalin_fixing'")
        return value


class SurgicalCaseUpdate(BaseModel):
    hn: Optional[str] = None
    an: Optional[str] = None
    vn: Optional[str] = None
    lab_number: Optional[str] = None
    is_express: Optional[bool] = None
    is_frozen_section: Optional[bool] = None
    clinical_diagnosis: Optional[str] = None
    collect_at: Optional[datetime] = None

    status: Optional[str] = None
    diagnosis_mode: Optional[str] = None

    pathologist_id: Optional[int] = None
    gross_at: Optional[datetime] = None
    gross_examiner_id: Optional[int] = None
    gross_assistant_id: Optional[int] = None

    clinician_name: Optional[str] = None
    hospital_id: Optional[int] = None
    department_id: Optional[int] = None
    medical_scheme_id: Optional[int] = None

    # Workflow Flags
    # is_processed, is_slide_prepped, is_reported, report_at, has_malignancy,
    # has_critical, is_pending, pending_reason, discard_status and
    # consult_report_out_at are deliberately not here: processing, the
    # diagnosis form, sign-out and the disposal batch write them. The
    # registration form used to send the first three as false on every edit,
    # which un-reported a signed-out case. is_grossed and status are the
    # grossing screen's; see crud.surgical_case.update_case.
    is_extended_fix: Optional[bool] = None
    is_grossed: Optional[bool] = None

    is_out_lab_consult: Optional[bool] = None
    consult_status: Optional[str] = None
    # consult_pdf_path is deliberately not here: only the upload endpoint may
    # set it, since the download, replace and clear endpoints open or delete
    # whatever file it names. Nor are consult_pdf_approved_by_id/_at: the
    # approver is printed on the consult cover as its signature, so only
    # POST /{id}/consult-pdf/approve records one, as the caller.
    consult_pdf_received_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class SurgicalCaseResponse(SurgicalCaseBase):
    id: int
    accession_no: str
    patient_id: int
    registrar_id: int
    status: str
    diagnosis_mode: str

    # --- เพิ่มฟิลด์เหล่านี้เพื่อรองรับ Cancellation ---
    is_cancelled: bool
    cancelled_at: Optional[datetime] = None
    cancelled_by_id: Optional[int] = None
    cancel_reason: Optional[str] = None

    # ฟิลด์สถานะและเจ้าหน้าที่
    is_extended_fix: bool
    is_grossed: bool
    is_processed: bool
    is_slide_prepped: bool
    is_reported: bool
    is_pending: bool
    pending_reason: Optional[str] = None
    is_out_lab_consult: bool = False
    consult_status: Optional[str] = None
    consult_no: Optional[str] = None  # latest round, e.g. S26-01234-C2
    consult_pdf_path: Optional[str] = None
    consult_report_out_at: Optional[datetime] = None
    consult_pdf_received_at: Optional[datetime] = None
    consult_pdf_approved_by_id: Optional[int] = None
    consult_pdf_approved_at: Optional[datetime] = None

    # Computed: whether any block on this case has ever had an IHC stain
    # ordered (see get_cases in crud/surgical_case.py — not a stored column).
    has_ihc: bool = False

    # Computed: display name of the consult PDF approver (see get_case in
    # crud/surgical_case.py — not a stored column).
    consult_pdf_approver_name: Optional[str] = None

    has_malignancy: Optional[bool] = None
    has_critical: Optional[bool] = None

    stain_quality: Optional[str] = None
    tissue_quality: Optional[str] = None
    slide_quality: Optional[str] = None
    quality_comment: Optional[str] = None

    registered_at: datetime
    collect_at: Optional[datetime] = None
    gross_at: Optional[datetime] = None
    report_at: Optional[datetime] = None
    current_signers: List[SurgicalReportResponse] = []
    user_signed_status: bool = False

    # Relationships
    patient: Optional[PatientResponse] = None
    hospital: Optional[HospitalResponse] = None
    department: Optional[DepartmentResponse] = None
    medical_scheme: Optional[MedicalSchemeResponse] = None
    specimens: List[SurgicalSpecimenResponse] = []

    # ข้อมูล User ที่เกี่ยวข้อง ( examiners / assistant )
    pathologist: Optional[UserResponse] = None
    gross_examiner: Optional[UserResponse] = None
    gross_assistant: Optional[UserResponse] = None
    registerer: Optional[UserResponse] = None
    
    specimen_storage_status: Optional[str] = None
    specimen_storage_container: Optional[str] = None
    specimen_storage_at: Optional[datetime] = None
    specimen_storage_by_id: Optional[int] = None
    specimen_storer: Optional[UserResponse] = None

    discard_status: bool = False
    discard_at: Optional[datetime] = None
    discard_by_id: Optional[int] = None
    specimen_disposer: Optional[UserResponse] = None

    reports: List[SurgicalReportResponse] = []
    request_files: List[SurgicalRequestFileResponse] = []

class SurgicalCasePaginationResponse(BaseModel):
    items: List[SurgicalCaseResponse]
    total: int

    model_config = ConfigDict(from_attributes=True)


class StoredSpecimenPaginationResponse(SurgicalCasePaginationResponse):
    """ชิ้นเนื้อที่จัดเก็บแล้ว + เกณฑ์อายุที่ backend ใช้บล็อกจริง

    ส่ง retention_days ไปด้วยเพื่อให้หน้าจอโชว์เกณฑ์ตัวเดียวกับที่ create_batch ใช้
    แทนที่จะ hardcode ฝั่ง frontend — pattern เดียวกับ NongyneDisposalCandidateList
    """

    retention_days: int


class CaseCancelRequest(BaseModel):
    reason: str


class OutLabConsultRequest(BaseModel):
    """Flag a case for out-lab consult on its own, without signing the report off."""
    reason: str = Field(..., min_length=1)


class OutLabConsultStateResponse(BaseModel):
    is_out_lab_consult: bool
    consult_status: Optional[str] = None
    consult_no: Optional[str] = None  # latest round, e.g. S26-01234-C2
    consult_reason: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class SpecimenStorageBulkUpdate(BaseModel):
    case_ids: List[int]
    container_number: str

class CostItem(BaseModel):
    test_id: int
    test_name: str
    category: str
    quantity: int
    unit_price: float
    total_price: float

    model_config = ConfigDict(from_attributes=True)

class CostSummaryResponse(BaseModel):
    items: List[CostItem]
    grand_total: float

    model_config = ConfigDict(from_attributes=True)


class CaseBillingSummary(BaseModel):
    case_id: int
    accession_no: str
    hn: Optional[str] = None
    patient_name: str
    status: str
    registered_at: datetime
    items: List[CostItem]
    grand_total: float

    model_config = ConfigDict(from_attributes=True)


class HospitalBillingResponse(BaseModel):
    items: List[CaseBillingSummary]
    total_cases: int
    all_cases_grand_total: float

    model_config = ConfigDict(from_attributes=True)
