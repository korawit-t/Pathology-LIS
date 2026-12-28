# app/schemas/surgical_bulk.py
from pydantic import BaseModel
from typing import List, Literal, Optional, Dict
from datetime import datetime


class DiagnosisEntry(BaseModel):
    id: Optional[int] = None  # specimen_id
    diagnosis: Optional[str] = None
    microscopic_description: Optional[str] = None
    is_active: bool = True


class BulkSaveDraft(BaseModel):
    case_id: int
    diagnosis_mode: str  # "individual" | "integrated" | "clean"

    # --- ส่วนที่ 1: ข้อมูลที่จะไป SurgicalCase ---
    clinical_diagnosis: Optional[str] = None
    has_malignancy: bool = False
    has_critical: bool = False
    is_pending: bool = False
    pending_reason: Optional[str] = None
    is_out_lab_consult: Optional[bool] = None
    consult_reason: Optional[str] = None
    consult_report_out_at: Optional[datetime] = None

    # --- Quality Assessment ---
    stain_quality: Optional[str] = None
    tissue_quality: Optional[str] = None
    slide_quality: Optional[str] = None
    quality_comment: Optional[str] = None

    # --- ส่วนที่ 2: ข้อมูลที่จะไป SurgicalSpecimen ---
    # 🚩 ห้ามเอาออก! เพราะหมอพิมพ์ Gross ที่หน้า Report แล้วกด Save Bulk
    # Backend จะได้เอา Dict นี้ไปวนลูปอัปเดตตาราง specimen ได้
    # Only the texts edited on that page: an unedited one sent back would undo
    # what the gross room has written since the page was opened.
    gross_descriptions: Dict[int, str]  # { specimen_id: gross_text }
    # The gross text of every specimen as the page loaded it. See
    # assert_gross_unchanged. None (an older page) is not checked.
    base_gross_descriptions: Optional[Dict[int, str]] = None

    # --- ส่วนที่ 3: ข้อมูลที่จะไป SurgicalDiagnosis ---
    case_diagnosis_text: Optional[str] = None  # สำหรับ CASE level
    diagnoses: Dict[int, DiagnosisEntry]  # สำหรับ SPECIMEN level

    # What kind of update a report after a signed one is, and why. Both are
    # printed in its heading. Ignored for the first report; a type of None (an
    # older page) leaves what the draft has.
    global_entry_type: Optional[Literal["Addendum", "Corrected", "Revised"]] = None
    global_revision_reason: Optional[str] = None

    pathologists: List[dict]
    signed_by_id: Optional[int] = None

    # The newest diagnosis row the page loaded, 0 for a case that had none.
    # Every save writes new rows, so another number on the server means someone
    # has saved since. None (an older page) is not checked.
    base_diagnosis_id: Optional[int] = None
