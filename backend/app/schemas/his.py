"""
Pydantic schemas for HIS patient query results and HIS configuration info.
"""
from datetime import datetime
from pydantic import ConfigDict, BaseModel
from typing import Dict, Optional


class HisPatientResult(BaseModel):
    """Single patient/lab-order result from the HOSxP database."""
    an: Optional[str] = None          # AN (admission number, 9 digits: BE year + running)
    vn: Optional[str] = None          # VN (visit number, 12 digits: YYMMDD + running)
    hn: Optional[str] = None          # Hospital Number
    gender: Optional[str] = None      # Gender name (ชาย/หญิง)
    gender_code: Optional[int] = None # Gender code (1=male, 2=female in HOSxP)
    nationality: Optional[str] = None
    pname: Optional[str] = None       # Title/prefix (นาย/นาง/น.ส.)
    fname: Optional[str] = None       # First name
    lname: Optional[str] = None       # Last name
    birthday: Optional[str] = None    # Birthday as string
    cid: Optional[str] = None         # Citizen ID
    lab_order_number: Optional[str] = None
    doctor: Optional[str] = None      # Requesting doctor
    order_date: Optional[str] = None  # Order date as string
    department: Optional[str] = None  # Ordering department
    form_name: Optional[str] = None   # Lab form name
    ward: Optional[str] = None
    pttype: Optional[str] = None      # Patient type / medical scheme
    age: Optional[int] = None         # Calculated age in years

    model_config = ConfigDict(from_attributes=True)


class HisSearchParams(BaseModel):
    """Query parameters for HIS patient search."""
    hn: Optional[str] = None
    date_start: str  # yyyy-mm-dd
    date_end: str    # yyyy-mm-dd


class HisInfo(BaseModel):
    """GET /his/info — which HIS is connected and what it supports."""
    configured: bool                  # a HIS connection is set up and usable
    his_type: str                     # HIS_TYPE key, e.g. "hosxp", "custom"
    display_name: str                 # name shown to users, e.g. "HOSxP", "SSB"
    features: Dict[str, bool]         # HisFeature key -> available right now
    hospital_id: Optional[int] = None  # the hospital this HIS belongs to; None = not known


class HisInboxStatus(BaseModel):
    """GET /his/inbox-status — HIS_TYPE=file only: is the HIS's folder being
    read, and when did the newest order file arrive. Lets the search screen
    tell "no orders today" from "the folder can't be reached"."""
    last_file_at: Optional[datetime] = None    # when the HIS wrote the newest file seen
    last_scan_at: Optional[datetime] = None    # last check of the folder (None: not checked yet)
    last_scan_error: Optional[str] = None      # why the last check could not read the folder
